import { StrictMode } from 'react';
import { createRoot } from 'react-dom/client';
import './theme/theme.css';
import { applyTokens } from './theme/tokens';
import { connect } from './api/socket';
import App from './App';

applyTokens();
connect();

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <App />
  </StrictMode>,
);
