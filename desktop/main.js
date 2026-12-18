'use strict';
// Electron launcher: starts Ollama + local server with RAM-safe env, opens Local AI Workspace, grants localhost mic/camera permissions, cleans up on exit.
const { app, BrowserWindow, shell, session, desktopCapturer } = require('electron');
const { spawn } = require('child_process');
const http = require('http');
const path = require('path');

const APP_PORT = 3001;
const OLLAMA_PORT = 11434;
const APP_URL = `http://127.0.0.1:${APP_PORT}/ollama-chat/`;

const children = [];
let mainWindow = null;

function httpOk(url, timeoutMs = 2500) {
  return new Promise((resolve) => {
    const req = http.get(url, (res) => {
      res.resume();
      resolve(res.statusCode >= 200 && res.statusCode < 300);
    });
    req.setTimeout(timeoutMs, () => { req.destroy(); resolve(false); });
    req.on('error', () => resolve(false));
  });
}

async function waitFor(url, timeoutMs) {
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    if (await httpOk(url, 1500)) return true;
    await new Promise((r) => setTimeout(r, 400));
  }
  return false;
}

function appServerPaths() {
  if (app.isPackaged) {
    const root = path.join(process.resourcesPath, 'app');
    return { script: path.join(root, 'ollama-chat', 'server.py'), cwd: root };
  }
  const devRoot = path.join(__dirname, '..', '..');
  return { script: path.join(devRoot, 'ollama-chat', 'server.py'), cwd: devRoot };
}

function iconPath() {
  const candidates = [
    path.join(process.resourcesPath || '', 'app', 'ollama-chat', 'launcher-icon.ico'),
    path.join(__dirname, '..', 'launcher-icon.ico'),
  ];
  const fs = require('fs');
  return candidates.find((p) => { try { return fs.existsSync(p); } catch { return false; } });
}

async function ensureOllama() {
  if (await httpOk(`http://127.0.0.1:${OLLAMA_PORT}/api/tags`, 2000)) return;
  const env = {
    ...process.env,
    OLLAMA_NUM_PARALLEL: '1',
    OLLAMA_MAX_LOADED_MODELS: '1',
    OLLAMA_KEEP_ALIVE: '3m',
    LLAMA_ARG_CACHE_RAM: '1024',
    OLLAMA_CACHE_RAM: '1024',
  };
  const child = spawn('ollama', ['serve'], { env, windowsHide: true, stdio: 'ignore' });
  child.on('error', () => {});
  children.push(child);
  await waitFor(`http://127.0.0.1:${OLLAMA_PORT}/api/tags`, 12000);
}

async function ensureAppServer() {
  if (await httpOk(`http://127.0.0.1:${APP_PORT}/api/health`, 2000)) return;
  const { script, cwd } = appServerPaths();
  const child = spawn('python', [script, String(APP_PORT), '--auto-shutdown'], {
    cwd,
    windowsHide: true,
    stdio: 'ignore',
  });
  child.on('error', () => {});
  children.push(child);
  await waitFor(`http://127.0.0.1:${APP_PORT}/api/health`, 20000);
}

function killChildren() {
  for (const child of children) {
    try { child.kill(); } catch { /* already gone */ }
  }
  children.length = 0;
}

function setupPermissions() {
  const ses = session.defaultSession;
  if (!ses) return;
  const isLocal = (url) => {
    try {
      const u = new URL(String(url || ''));
      return u.hostname === '127.0.0.1' || u.hostname === 'localhost';
    } catch { return false; }
  };
  const allow = new Set(['media', 'microphone', 'audioCapture', 'camera', 'videoCapture', 'notifications', 'clipboard-read', 'clipboard-sanitized-write', 'fullscreen']);
  ses.setPermissionRequestHandler((_webContents, permission, callback, details) => {
    const url = (details && details.requestingUrl) || '';
    callback(isLocal(url) && allow.has(permission));
  });
  ses.setPermissionCheckHandler((_webContents, permission, requestingOrigin) => {
    return isLocal(requestingOrigin || '') && (allow.has(permission) || permission === 'media');
  });
  if (typeof ses.setDevicePermissionHandler === 'function') {
    ses.setDevicePermissionHandler((details) => {
      const origin = (details && (details.origin || details.requestingOrigin)) || '';
      const type = String((details && details.deviceType) || '');
      return isLocal(origin) && ['microphone', 'camera', 'speaker', 'audioinput', 'videoinput', 'audiooutput'].includes(type);
    });
  }
  if (typeof ses.setDisplayMediaRequestHandler === 'function') {
    ses.setDisplayMediaRequestHandler(async (_request, callback) => {
      try {
        const sources = await desktopCapturer.getSources({ types: ['screen'] });
        callback(sources[0] ? { video: sources[0] } : {});
      } catch {
        callback({});
      }
    });
  }
}

async function createWindow() {
  await ensureOllama();
  await ensureAppServer();

  mainWindow = new BrowserWindow({
    width: 1320,
    height: 860,
    minWidth: 980,
    minHeight: 640,
    title: 'Local â€” AI Workspace',
    icon: iconPath(),
    backgroundColor: '#FAF9F5',
    autoHideMenuBar: true,
    show: false,
    webPreferences: {
      contextIsolation: true,
      nodeIntegration: false,
      sandbox: true,
    },
  });

  mainWindow.once('ready-to-show', () => mainWindow.show());
  mainWindow.webContents.setWindowOpenHandler(({ url }) => {
    if (/^https?:\/\//i.test(url) && !url.startsWith(`http://127.0.0.1:${APP_PORT}`) && !url.startsWith(`http://localhost:${APP_PORT}`)) {
      shell.openExternal(url).catch(() => {});
      return { action: 'deny' };
    }
    return { action: 'allow' };
  });
  mainWindow.on('closed', () => { mainWindow = null; });

  await mainWindow.loadURL(APP_URL);
}

const gotLock = app.requestSingleInstanceLock();
if (!gotLock) {
  app.quit();
} else {
  app.on('second-instance', () => {
    if (mainWindow) {
      if (mainWindow.isMinimized()) mainWindow.restore();
      mainWindow.focus();
    }
  });

  app.whenReady().then(() => {
    setupPermissions();
    return createWindow();
  }).catch(() => {
    // Last resort: still open a window so the user sees the app shell/error.
    try { setupPermissions(); createWindow(); } catch { /* noop */ }
  });

  app.on('activate', () => {
    if (BrowserWindow.getAllWindows().length === 0) createWindow();
  });

  app.on('before-quit', killChildren);
  app.on('will-quit', killChildren);
  app.on('window-all-closed', () => {
    killChildren();
    if (process.platform !== 'darwin') app.quit();
  });
}

