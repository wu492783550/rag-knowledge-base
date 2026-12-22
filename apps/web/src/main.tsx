import React from 'react';
import ReactDOM from 'react-dom/client';
import { ConfigProvider } from 'antd';
import zhCN from 'antd/locale/zh_CN';
import { App } from './app/App';
import './app/styles.css';

if (import.meta.env.DEV && import.meta.env.MODE === 'localtest') {
  window.location.replace('http://127.0.0.1:18080/');
} else ReactDOM.createRoot(document.getElementById('root')!).render(
  <React.StrictMode>
    <ConfigProvider locale={zhCN} button={{ autoInsertSpace: false }} theme={{ token: { colorPrimary: '#397fe9', borderRadius: 6 } }}>
      <App />
    </ConfigProvider>
  </React.StrictMode>,
);


