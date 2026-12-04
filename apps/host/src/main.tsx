import { StrictMode } from 'react';
import { createRoot } from 'react-dom/client';
import './styles/globals.css';
import { App } from './app/App';
import { installDropGuard } from './components/DropZone';

const el = document.getElementById('root');
if (!el) throw new Error('#root missing');

installDropGuard();

createRoot(el).render(
  <StrictMode>
    <App />
  </StrictMode>,
);
