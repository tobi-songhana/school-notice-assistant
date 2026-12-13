"""Verify encrypted JWC sessions before opening an isolated CAS browser."""
from __future__ import annotations

import json
import threading
import time
from pathlib import Path
from typing import Any, Callable
from urllib.parse import parse_qs, urljoin, urlparse

from .config_store import ConfigStore

import requests
from bs4 import BeautifulSoup

from .webplus import _decode_response, _is_authentication_page


def _school_domain(domain: str) -> bool:
    host = domain.lstrip('.').casefold()
    return host == 'suda.edu.cn' or host.endswith('.suda.edu.cn')


def _usable_cookies(cookies) -> list[dict[str, Any]]:
    now = time.time()
    return [item for item in cookies if isinstance(item, dict)
            and item.get('name') and isinstance(item.get('value'), str)
            and _school_domain(str(item.get('domain', '')))
            and (not isinstance(item.get('expires'), (int, float))
                 or item['expires'] <= 0 or item['expires'] > now)]


def _article_readable(url: str, html: str) -> bool:
    if (urlparse(url).hostname or '').casefold() != 'jwc.suda.edu.cn':
        return False
    if _is_authentication_page(url, html):
        return False
    body = BeautifulSoup(html, 'html.parser').select_one('.wp_articlecontent')
    return body is not None and bool(body.get_text(strip=True) or body.find('img'))


class JWCAuthError(RuntimeError):
    pass


class JWCAuthCancelled(JWCAuthError):
    pass


class JWCAuthTimeout(JWCAuthError):
    pass


def apply_cookies(session, cookies) -> int:
    """Copy captured CAS cookies onto a requests session (memory only)."""
    applied = 0
    for item in _usable_cookies(cookies):
        expiry = item.get('expires')
        session.cookies.set(
            str(item['name']), str(item['value']),
            domain=str(item.get('domain', '')),
            path=str(item.get('path') or '/'),
            secure=bool(item.get('secure', False)),
            expires=int(expiry) if isinstance(expiry, (int, float)) and expiry > 0 else None,
        )
        applied += 1
    return applied


class JwcStore:
    """One encrypted record; settings edits invalidate in-flight login results."""

    def __init__(self, data_dir: Path):
        self.path = Path(data_dir) / 'jwc-auth.bin'
        self._crypto = ConfigStore(self.path)
        self._lock = threading.Lock()
        self._revision = 0

    def _read(self):
        try:
            raw = self._crypto._try_dpapi_decrypt(self.path.read_bytes())
            data = json.loads(raw or b'{}')
            if isinstance(data, dict) and isinstance(data.get('cookies', []), list):
                data['cookies'] = _usable_cookies(data.get('cookies', []))
                return data
        except FileNotFoundError:
            pass
        except OSError:
            raise JWCAuthError('无法读取教务处登录信息') from None
        except (ValueError, TypeError):
            pass
        return {}

    def _write(self, data):
        sealed = self._crypto._try_dpapi_encrypt(json.dumps(data).encode())
        if not sealed:
            raise JWCAuthError('DPAPI 加密失败，未保存教务处登录信息')
        temp = self.path.with_suffix('.tmp')
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            try:
                temp.write_bytes(sealed)
                temp.replace(self.path)
            finally:
                temp.unlink(missing_ok=True)
        except OSError:
            raise JWCAuthError('无法写入教务处登录信息') from None

    def status(self):
        with self._lock:
            data = self._read()
            return dict(saved=bool(data.get('username') and data.get('password')),
                        session=bool(data.get('cookies')), paused=bool(data.get('paused')))

    def account_name(self):
        with self._lock:
            return self._read().get('username', '')

    def save(self, username, password):
        if not isinstance(username, str) or not username.strip() or not isinstance(password, str) or not password:
            raise ValueError('请填写教务处账号和密码')
        with self._lock:
            data = self._read()
            if data.get('username') != username.strip():
                data = {}
            data.update(username=username.strip(), password=password, paused=False)
            self._write(data)
            self._revision += 1

    def clear(self):
        with self._lock:
            try:
                self.path.unlink(missing_ok=True)
            except OSError:
                raise JWCAuthError('无法清除教务处登录信息') from None
            self._revision += 1

    def snapshot(self):
        with self._lock:
            return self._revision, self._read()

    def update_session(self, revision, cookies, *, paused):
        with self._lock:
            if self._revision != revision:
                raise JWCAuthCancelled('登录设置已修改，请重新同步')
            data = self._read()
            data.update(cookies=_usable_cookies(cookies), paused=paused)
            self._write(data)


_JWC = 'jwc.suda.edu.cn'
_CAS = 'auth.suda.edu.cn'


def _trusted(url, hosts=(_JWC, _CAS)):
    try:
        parsed = urlparse(url)
        return (parsed.scheme == 'https' and parsed.hostname in hosts and parsed.port in (None, 443)
                and parsed.username is None and '\\' not in url and not any(c.isspace() for c in url))
    except ValueError:
        return False


def _login_url(url):
    if not _trusted(url, (_CAS,)):
        return False
    parsed = urlparse(url)
    services = parse_qs(parsed.query, keep_blank_values=True).get('service', [])
    return (parsed.path == '/cas/login' and not parsed.params
            and all(_trusted(service, (_JWC,)) for service in services))


def _redirect_target(origin, location):
    # WebPlus emits an absolute HTTP redirect from page.htm to page.psp.
    # Upgrade this specific article redirect before making any request.
    target = urljoin(origin, location)
    if (target.startswith('http://jwc.suda.edu.cn/') and _trusted(origin, (_JWC,))
            and urlparse(target).path.endswith('/page.psp')):
        return 'https:' + target[5:]
    return target


def _restrict_browser(route):
    request = route.request
    post = request.method == 'POST'
    if not _trusted(request.url) or (post and not _login_url(request.url)) or request.method not in ('GET', 'HEAD', 'POST'):
        return route.abort()
    # Playwright does not re-run a route handler for every redirect. Never
    # forward the submitted form via a 307/308, even to a trusted host.
    if post or request.is_navigation_request():
        response = route.fetch(max_redirects=0, timeout=15000)
        if 300 <= response.status < 400:
            location = response.headers.get('location')
            target = _redirect_target(request.url, location or '')
            if (not location or not _trusted(target)
                    or (post and response.status not in (301, 302, 303))):
                return route.abort()
            if target != urljoin(request.url, location):
                return route.fulfill(response=response, headers={**response.headers, 'location': target})
        return route.fulfill(response=response)
    return route.continue_()


class JWCAuthManager:
    """Reuse a verified session, then try one CAS submission before manual login."""

    def __init__(
        self,
        store: JwcStore | None = None,
        *,
        playwright_factory: Callable[[], Any] | None = None,
        session_factory: Callable[[], Any] = requests.Session,
    ):
        self.store = store
        self._playwright_factory = playwright_factory
        self._session_factory = session_factory
        self._login_lock = threading.Lock()
        self._cancel_login = threading.Event()

    def cancel_login(self) -> None:
        self._cancel_login.set()

    def login(
        self,
        target_url: str,
        *,
        cancel_event=None,
        on_status: Callable[[str], None] | None = None,
        timeout_seconds: float = 600,
    ) -> list[dict[str, Any]]:
        """Return verified cookies, opening a visible browser only if needed."""
        if not self._login_lock.acquire(blocking=False):
            raise JWCAuthError('教务处登录窗口已打开，请先完成或关闭该窗口')
        try:
            return self._login(target_url, cancel_event=cancel_event,
                               on_status=on_status, timeout_seconds=timeout_seconds)
        finally:
            self._login_lock.release()

    def _verify_cookies(self, target_url, cookies) -> list[dict[str, Any]] | None:
        # Verify with the same HTTP stack used by sync; a browser redirect alone
        # does not prove that the session can read protected articles.
        with self._session_factory() as session:
            if not apply_cookies(session, cookies):
                return None
            try:
                url = target_url
                for _ in range(8):
                    if not _trusted(url):
                        raise JWCAuthError('拒绝不安全的教务处跳转')
                    response = session.get(url, timeout=(4, 12), allow_redirects=False)
                    if response.status_code in (401, 403):
                        return None
                    response.raise_for_status()
                    if not response.is_redirect:
                        break
                    url = _redirect_target(url, response.headers['Location'])
                else:
                    raise JWCAuthError('教务处跳转次数过多')
            except requests.RequestException as exc:
                raise JWCAuthError('验证教务处登录态时网络失败，请重试') from exc
            if not _trusted(response.url, (_JWC,)) or not _article_readable(response.url, _decode_response(response)):
                return None
            metadata = {(c['name'], c['domain'], c.get('path', '/')): c for c in _usable_cookies(cookies)}
            merged = {}
            for c in session.cookies:
                if _school_domain(c.domain):
                    key = (c.name, c.domain, c.path or '/')
                    # Keep browser-only attributes when replacing a cookie.
                    merged[key] = {**metadata.get(key, {}), 'name': c.name, 'value': c.value,
                                   'domain': c.domain, 'path': c.path or '/', 'secure': c.secure,
                                   'expires': c.expires or -1}
            return list(merged.values())

    def _login(self, target_url, *, cancel_event, on_status, timeout_seconds):
        if not _trusted(target_url, (_JWC,)):
            raise JWCAuthError('只能验证教务处官方 HTTPS 公告地址')
        if self._cancel_login.is_set() or (cancel_event is not None and cancel_event.is_set()):
            raise JWCAuthCancelled('用户取消教务处登录')
        notify = on_status or (lambda message: None)
        revision, data = self.store.snapshot() if self.store else (0, {})
        paused = bool(data.get('paused'))
        if data.get('cookies'):
            notify('正在验证已保存的教务处会话')
            verified = self._verify_cookies(target_url, data['cookies'])
            if verified:
                self.store.update_session(revision, verified, paused=paused)
                return verified
            self.store.update_session(revision, [], paused=paused)
        if data.get('username') and data.get('password') and not paused:
            notify('正在通过苏大统一认证自动登录')
            def before_submit():
                nonlocal paused
                # Persist before sending: even a crash must not cause retries.
                self.store.update_session(revision, [], paused=True)
                paused = True
            verified = self._browser(target_url, cancel_event, min(timeout_seconds, 16),
                                     credentials=data, before_submit=before_submit)
            if verified:
                self.store.update_session(revision, verified, paused=False)
                return verified
        notify('请在弹出的苏大统一认证页面完成登录或验证码验证')
        verified = self._browser(target_url, cancel_event, timeout_seconds)
        if self.store:
            self.store.update_session(revision, verified, paused=paused)
        notify('教务处登录态验证成功，继续同步')
        return verified

    @staticmethod
    def _submit(page, credentials, before_submit):
        if not _login_url(page.url):
            return False
        challenge = page.locator('input[name*=captcha i]:visible, input[id*=captcha i]:visible, '
                                 'input[autocomplete=one-time-code]:visible, iframe[src*=captcha i]:visible, '
                                 '[id*=slider i]:visible, [class*=captcha i]:visible')
        if challenge.count():
            return False
        password = page.locator('input[type=password]:visible')
        if password.count() != 1:
            return False
        form = password.locator('xpath=ancestor::form[1]')
        if form.count() != 1 or not _login_url(form.evaluate('f => f.action')):
            return False
        username = form.locator('input[name=username]:visible, input#username:visible, input[autocomplete=username]:visible')
        button = form.locator('button[type=submit]:visible, input[type=submit]:visible, '
                              'button:not([type]):visible, input#login-submit[type=button]:visible')
        if (username.count() != 1 or button.count() != 1 or not _login_url(page.url)
                or not button.evaluate('b => b.form.method === "post" && !b.hasAttribute("formaction") && !b.hasAttribute("formmethod")')):
            return False
        # Pin the actual DOM elements: locators can silently resolve again on
        # a different document if the page navigates between checks and fills.
        user_field = username.element_handle(timeout=2000)
        pass_field = password.element_handle(timeout=2000)
        submit = button.element_handle(timeout=2000)
        if not _login_url(page.url) or not _login_url(submit.evaluate('b => b.form.action')):
            return False
        before_submit()
        user_field.fill(credentials['username'], timeout=2000)
        pass_field.fill(credentials['password'], timeout=2000)
        if challenge.count() or not _login_url(page.url) or not _login_url(submit.evaluate('b => b.form.action')):
            return False
        submit.click(timeout=3000)
        return True

    def _browser(self, target_url, cancel_event, timeout_seconds, *, credentials=None, before_submit=None):
        automatic = credentials is not None
        factory = self._playwright_factory
        if factory is None:
            try:
                from playwright.sync_api import sync_playwright
            except ImportError as exc:
                raise JWCAuthError("缺少 Playwright，无法打开统一认证窗口") from exc
            factory = sync_playwright

        deadline = time.monotonic() + max(1.0, float(timeout_seconds))
        try:
            with factory() as playwright:
                browser = playwright.chromium.launch(channel="chrome", headless=automatic)
                try:
                    context = browser.new_context(no_viewport=True, service_workers='block' if automatic else 'allow')
                    if automatic:
                        sent = False

                        def guard(route):
                            nonlocal sent
                            if route.request.method == 'POST':
                                if sent:
                                    return route.abort()
                                sent = True
                            return _restrict_browser(route)

                        context.route('**/*', guard)
                    page = context.new_page()
                    submitted = False
                    page.goto(target_url, wait_until="domcontentloaded", timeout=30_000)
                    last_verification = -float('inf')
                    while True:
                        if self._cancel_login.is_set() or (cancel_event is not None and cancel_event.is_set()):
                            raise JWCAuthCancelled("用户取消教务处登录")
                        if time.monotonic() >= deadline:
                            if automatic:
                                return None
                            raise JWCAuthTimeout("等待统一认证超时")
                        if page.is_closed():
                            raise JWCAuthCancelled("统一认证窗口已关闭")
                        host = urlparse(page.url).hostname or ''
                        if not _school_domain(host) or not _trusted(page.url, (_JWC, _CAS) if automatic else (host,)):
                            raise JWCAuthError('拒绝不安全的统一认证跳转')
                        if automatic and host == _CAS and not submitted:
                            # The CAS shell can mount the form after DOMContentLoaded.
                            page.locator('input[type=password]:visible').first.wait_for(timeout=3500)
                            if not self._submit(page, credentials, before_submit):
                                return None
                            submitted = True
                            continue
                        if (host == "jwc.suda.edu.cn" and time.monotonic() - last_verification >= 2
                                and _article_readable(page.url, page.content())):
                            last_verification = time.monotonic()
                            verified = self._verify_cookies(target_url, context.cookies())
                            if verified:
                                return verified
                        page.wait_for_timeout(250)
                finally:
                    browser.close()
        except (JWCAuthCancelled, JWCAuthTimeout, JWCAuthError):
            raise
        except Exception as exc:
            if automatic:
                # Incompatible form/driver: do not retry or expose Playwright's
                # call log, which may contain field values.
                if self._cancel_login.is_set() or (cancel_event is not None and cancel_event.is_set()):
                    raise JWCAuthCancelled('用户取消教务处登录') from None
                return None
            raise JWCAuthError(f"统一认证失败：{type(exc).__name__}") from None
