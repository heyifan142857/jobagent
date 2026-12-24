import React from 'react';
import ReactDOM from 'react-dom/client';
import { BrowserRouter } from 'react-router-dom';

import { App } from './App';
import './index.css';

/** 禁用页面全局文件拖放打开，保留上传组件内的拖放功能 */
function disableGlobalFileDrop() {
  const handler = (e: DragEvent) => {
    const target = e.target as HTMLElement | null;
    if (!target?.closest('[data-dropzone]')) {
      e.preventDefault();
    }
  };
  document.addEventListener('dragover', handler);
  document.addEventListener('drop', handler);
}

disableGlobalFileDrop();

ReactDOM.createRoot(document.getElementById('root')!).render(
  <React.StrictMode>
    <BrowserRouter>
      <App />
    </BrowserRouter>
  </React.StrictMode>,
);
