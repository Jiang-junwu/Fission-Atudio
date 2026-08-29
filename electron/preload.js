const { contextBridge, ipcRenderer } = require('electron');

// 暴露给前端的安全 API
contextBridge.exposeInMainWorld('electronAPI', {
  platform: process.platform,
  isElectron: true,
  // v1.0.14.4: dev mode flag (from main process additionalArguments)
  isDev: process.argv.includes('--fission-dev=1'),
  // 更新相关
  checkForUpdates: () => ipcRenderer.invoke('check-for-updates'),
  downloadUpdate: () => ipcRenderer.invoke('download-update'),
  installUpdate: () => ipcRenderer.invoke('install-update'),
  onUpdateAvailable: (callback) => ipcRenderer.on('update-available', callback),
  onUpdateDownloaded: (callback) => ipcRenderer.on('update-downloaded', callback),
  onUpdateProgress: (callback) => ipcRenderer.on('update-progress', callback),
  onUpdateError: (callback) => ipcRenderer.on('update-error', callback),
});
