const SDK = '/assets/dingtalk-sdk.js';

function fail(message) {
  throw new Error(message);
}

async function bootstrap() {
  const response = await fetch('/api/v1/auth/config', { credentials: 'same-origin', signal: AbortSignal.timeout(20000) });
  if (!response.ok) fail('登录服务暂不可用，请稍后重试。');
  const config = await response.json();
  if (config.mode !== 'personal_pilot') fail('当前入口不是内测模式，已停止登录。');
  return config;
}

function availability(config) {
  if (config?.status === 'stopped') return '本次内测已停用，请联系管理员。';
  if (config?.enabled !== true || config.status !== 'ready') return '内测尚未配置完成，暂不能登录。';
  if (!config.client_id || !config.corp_id || !config.login_nonce
      || config.sdk?.url !== SDK || config.sdk?.api !== 'dd.requestAuthCode'
      || config.sdk?.version !== '3.1.0' || config.session?.csrf_cookie !== '__Host-a1_personal_csrf') {
    return '登录配置不完整，已停止登录。';
  }
  if (location.protocol !== 'https:') return '请从已配置的 HTTPS 入口打开管理中心。';
  if (!/DingTalk/i.test(navigator.userAgent)) return '请在钉钉内打开管理中心。';
  return '';
}

function loadSdk() {
  if (typeof window.dd?.requestAuthCode === 'function') return Promise.resolve(window.dd);
  return new Promise((resolve, reject) => {
    const script = document.createElement('script');
    script.src = SDK;
    script.async = true;
    const timer = setTimeout(() => {
      script.remove();
      reject(new Error('钉钉登录组件加载超时。'));
    }, 15000);
    script.onload = () => {
      clearTimeout(timer);
      resolve();
    };
    script.onerror = () => {
      clearTimeout(timer);
      script.remove();
      reject(new Error('钉钉登录组件不可用。'));
    };
    document.head.append(script);
  }).then(() => {
    if (typeof window.dd?.requestAuthCode !== 'function') fail('钉钉登录组件不可用。');
    return window.dd;
  });
}

function ready(sdk) {
  return new Promise((resolve, reject) => {
    if (typeof sdk?.ready !== 'function') return reject(new Error('钉钉组件尚未就绪，请重试。'));
    let settled = false;
    const finish = (error) => {
      if (settled) return;
      settled = true;
      clearTimeout(timer);
      error ? reject(new Error('钉钉组件尚未就绪，请重试。')) : resolve(sdk);
    };
    const timer = setTimeout(() => finish(true), 15000);
    try {
      sdk.error?.(() => finish(true));
      sdk.ready(() => finish(false));
    } catch {
      finish(true);
    }
  });
}

function requestCode(sdk, config) {
  return new Promise((resolve, reject) => {
    let settled = false;
    const finish = (error, value) => {
      if (settled) return;
      settled = true;
      clearTimeout(timer);
      error ? reject(new Error('钉钉免登未完成，请重试。')) : resolve(value);
    };
    const timer = setTimeout(() => finish(true), 15000);
    if (typeof sdk?.requestAuthCode !== 'function') return finish(true);
    try {
      const result = sdk.requestAuthCode({
        clientId: config.client_id,
        corpId: config.corp_id,
        onSuccess: (value) => typeof value?.code === 'string' && value.code ? finish(false, value.code) : finish(true),
        onFail: () => finish(true),
      });
      if (result && typeof result.then === 'function') {
        result.then(
          (value) => typeof value?.code === 'string' && value.code ? finish(false, value.code) : finish(true),
          () => finish(true),
        );
      }
    } catch {
      finish(true);
    }
  });
}

export async function loginWithDingTalk() {
  const config = await bootstrap();
  const reason = availability(config);
  if (reason) fail(reason);
  const sdk = await ready(await loadSdk());
  const code = await requestCode(sdk, config);
  const response = await fetch('/api/v1/auth/dingtalk', {
    method: 'POST',
    credentials: 'same-origin',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ code, login_nonce: config.login_nonce }),
  });
  if (!response.ok) {
    let message = '登录未完成，请重试。';
    try {
      const value = await response.json();
      message = value?.error?.message || message;
    } catch {}
    fail(message);
  }
  return response.json();
}
