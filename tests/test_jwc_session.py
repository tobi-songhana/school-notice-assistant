import sys
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
import requests

from app.jwc_auth import (
    JWCAuthCancelled, JWCAuthError, JWCAuthManager, JwcStore, _login_url, _restrict_browser,
)

TARGET = 'https://jwc.suda.edu.cn/ab/cd/c8620a123/page.htm'
CAS = 'https://auth.suda.edu.cn/cas/login'
COOKIES = [dict(name='JSESSIONID', value='private-token', domain='jwc.suda.edu.cn', path='/', expires=-1)]


@pytest.fixture
def store(tmp_path, monkeypatch):
    store = JwcStore(tmp_path)
    # Stand-in only; Windows DPAPI itself is tested separately.
    monkeypatch.setattr(store._crypto, '_try_dpapi_encrypt', lambda raw: raw[::-1])
    monkeypatch.setattr(store._crypto, '_try_dpapi_decrypt', lambda raw: raw[::-1])
    return store


@pytest.mark.skipif(sys.platform != 'win32', reason='Windows DPAPI')
def test_real_dpapi_reopen(tmp_path):
    store = JwcStore(tmp_path)
    store.save('student-example', 'private-password')
    store.update_session(store.snapshot()[0], COOKIES, paused=False)
    raw = store.path.read_bytes()
    assert all(value not in raw for value in (b'student-example', b'private-password', b'private-token'))
    reopened = JwcStore(tmp_path)
    assert reopened.status() == dict(saved=True, session=True, paused=False)
    assert reopened.snapshot()[1]['cookies'] == COOKIES


def test_account_switch_clear_and_late_result(store):
    store.save('student', ' pass ')
    rev, data = store.snapshot()
    assert data['password'] == ' pass '
    store.update_session(rev, COOKIES, paused=True)
    store.save('student', 'fresh')
    assert store.status() == dict(saved=True, session=True, paused=False)
    store.save('other', 'different')
    assert store.status() == dict(saved=True, session=False, paused=False)
    rev, _ = store.snapshot()
    store.clear()
    with pytest.raises(JWCAuthCancelled):
        store.update_session(rev, COOKIES, paused=False)
    assert not store.path.exists()
    assert store.status() == dict(saved=False, session=False, paused=False)


def test_no_plaintext_fallback(store, monkeypatch):
    store.save('student', 'old')
    original = store.path.read_bytes()
    monkeypatch.setattr(store._crypto, '_try_dpapi_encrypt', lambda raw: None)
    with pytest.raises(JWCAuthError, match='DPAPI'):
        store.save('other', 'new')
    assert store.path.read_bytes() == original


def test_second_sync_does_not_launch_browser(store, monkeypatch):
    manager = JWCAuthManager(store)
    browser = Mock(return_value=COOKIES)
    monkeypatch.setattr(manager, '_browser', browser)
    monkeypatch.setattr(manager, '_verify_cookies', lambda target, cookies: cookies)
    assert manager.login(TARGET) == manager.login(TARGET) == COOKIES
    assert browser.call_count == 1
    assert store.status() == dict(saved=False, session=True, paused=False)


@pytest.mark.parametrize('success', [True, False])
def test_auto_once_after_expiry_then_pause_if_failed(store, monkeypatch, success):
    store.save('student', 'pass')
    store.update_session(store.snapshot()[0], COOKIES, paused=False)
    manager = JWCAuthManager(store)
    calls = []
    def browser(*args, credentials=None, before_submit=None):
        calls.append('auto' if credentials else 'manual')
        if credentials:
            before_submit()
            assert store.status()['paused']
            return COOKIES if success else None
        return COOKIES
    monkeypatch.setattr(manager, '_browser', browser)
    monkeypatch.setattr(manager, '_verify_cookies', lambda *args: None)
    assert manager.login(TARGET) == COOKIES
    if success:
        assert calls == ['auto'] and not store.status()['paused']
    else:
        assert manager.login(TARGET) == COOKIES
        assert calls == ['auto', 'manual', 'manual'] and store.status()['paused']
        store.save('student', 'corrected')
        assert not store.status()['paused']


@pytest.mark.parametrize('url', [CAS.replace('https:', 'http:'), CAS.replace('edu.cn', 'edu.cn.evil.test'),
                                 CAS.replace('auth.', 'user@auth.'), CAS.replace('/cas/', ':8443/cas/'),
                                 CAS + '?service=https%3A%2F%2Fevil.test', CAS + '/other'])
def test_never_submit_untrusted_cas(url):
    assert not _login_url(url)
    assert not JWCAuthManager._submit(SimpleNamespace(url=url), {}, pytest.fail)


def test_visible_challenge_stays_manual():
    page = Mock(url=CAS)
    page.locator.return_value.count.return_value = 1
    assert not JWCAuthManager._submit(page, {}, pytest.fail)
    page.locator.return_value.fill.assert_not_called()


def test_only_one_verified_form_submission():
    page = Mock(url=CAS + '?service=' + TARGET)
    challenge, password, form, username, button = [Mock() for _ in range(5)]
    page.locator.side_effect = [challenge, password]
    challenge.count.return_value = 0
    password.locator.return_value = form
    form.locator.side_effect = [username, button]
    for elem in (password, form, username, button):
        elem.count.return_value = 1
    form.evaluate.return_value = CAS
    button.evaluate.return_value = True
    button.element_handle.return_value.evaluate.return_value = CAS
    pause = Mock()
    assert JWCAuthManager._submit(page, dict(username='name', password='pass'), pause)
    pause.assert_called_once()
    username.element_handle.return_value.fill.assert_called_once_with('name', timeout=2000)
    password.element_handle.return_value.fill.assert_called_once_with('pass', timeout=2000)
    button.element_handle.return_value.click.assert_called_once()


def test_post_redirect_does_not_replay_credentials():
    route = Mock()
    route.request.method = 'POST'
    route.request.url = CAS
    route.fetch.return_value = SimpleNamespace(status=307, headers={'location': TARGET})
    _restrict_browser(route)
    route.abort.assert_called_once()
    assert route.fetch.call_args.kwargs['max_redirects'] == 0


def test_verification_does_not_follow_insecure_redirect(store):
    session = requests.Session()
    response = requests.Response()
    response.status_code = 302
    response.headers['Location'] = 'http://jwc.suda.edu.cn/login'
    session.get = Mock(return_value=response)
    manager = JWCAuthManager(store, session_factory=lambda: session)
    with pytest.raises(JWCAuthError, match='跳转'):
        manager._verify_cookies(TARGET, COOKIES)
    session.get.assert_called_once()
    assert session.get.call_args.kwargs['allow_redirects'] is False
