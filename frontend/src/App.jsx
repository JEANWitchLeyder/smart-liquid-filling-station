import React, {lazy, Suspense, useEffect, useState} from 'react';
import {createRoot} from 'react-dom/client';
import {api, cloud, scenarios, time} from './api.js';
import {interceptDownloads} from './cloud/client.js';
import {useStation} from './useStation.js';
import {Action, Dialog, Icon} from './UI.jsx';
import Overview from './Overview.jsx';
import Live from './Live.jsx';
import {History} from './Records.jsx';
import {Experiments, Models} from './Scientific.jsx';
import {AILab} from './AILab.jsx';
import '@fontsource-variable/ibm-plex-sans/index.css';
import '@fontsource/ibm-plex-mono/400.css';
import '@fontsource/ibm-plex-mono/500.css';
import './style.css';

const ComparisonView = lazy(() => import('./comparison/ComparisonView.jsx'));
const nav = {
  overview: 'Overview',
  live: 'Production',
  simulation: '3D Simulation',
  experiments: 'Experiments',
  history: 'History',
  models: 'AI Model',
  ai: 'AI Lab',
};

function getRoute() {
  const [page, item] = location.hash.slice(1).split('/');
  if (page === 'production') return ['live'];
  return Object.hasOwn(nav, page) ? [page, item] : ['overview'];
}
function Navigation({page}) {
  return (
    <nav aria-label="Main navigation">
      {Object.entries(nav).map(([key, title]) => (
        <a key={key} href={'#' + key} aria-current={key === page ? 'page' : undefined}>
          {key === 'overview' && <Icon name="grid" />}
          {title}
        </a>
      ))}
    </nav>
  );
}
function AppHeader({page, live, reset}) {
  const [info, setInfo] = useState(false);
  return (
    <header className="topbar">
      <a className="brand" href="#overview">
        <Icon name="logo" />
        Fill Lab
      </a>
      <Navigation page={page} />
      <div className="tools">
        <span role="status" className={'connection ' + (live.connection === 'Connected' ? '' : 'warning')}>
          {live.connection} · Simulated
        </span>
        <Action icon="info" className="primary" title="Station information" onClick={() => setInfo(true)} />
        {page === 'overview' && <Action icon="reset" title="Reset camera" onClick={reset} />}
      </div>
      {info && (
        <Dialog title="Station 01" close={() => setInfo(false)}>
          <p>
            All measurements are simulated. The bottle shows simulated liquid quantity. The scale and chart use measured
            sensor values.
          </p>
          <p>
            {live.connection} · {live.feed} · {time(live.station?.last_seen_at)} Asia/Taipei
          </p>
          <p>
            {cloud
              ? 'This edition runs the same Python station, controllers and model in your browser. MQTT and MySQL are replaced by in-memory tables; finished records stay in this browser. '
              : ''}
            Production controls the MQTT station. The paired simulation runs independently. Overview performance uses
            the most recent stored experiment.
          </p>
          <p>Drag to rotate, scroll to zoom or double-click to restore the camera.</p>
        </Dialog>
      )}
    </header>
  );
}
function App() {
  const [[page, selected], setRoute] = useState(getRoute);
  const [camera, setCamera] = useState(0);
  const [models, setModels] = useState([]);
  const [scenarioOptions, setScenarioOptions] = useState(scenarios);
  const live = useStation();
  useEffect(() => {
    function change() {
      setRoute(getRoute());
      window.scrollTo(0, 0);
    }
    window.addEventListener('hashchange', change);
    api('/scenarios')
      .then(setScenarioOptions)
      .catch(() => {});
    return () => window.removeEventListener('hashchange', change);
  }, []);
  useEffect(() => {
    const refresh = () =>
      api('/models')
        .then(setModels)
        .catch(() => {});
    refresh();
    const timer = setInterval(refresh, 10000);
    return () => clearInterval(timer);
  }, [page]);
  return (
    <div className={'shell ' + page}>
      <a
        href="#main-content"
        className="skip"
        onClick={(e) => {
          e.preventDefault();
          document.querySelector('main').focus();
        }}
      >
        Skip to main content
      </a>
      <AppHeader page={page} live={live} reset={() => setCamera((c) => c + 1)} />
      <main id="main-content" tabIndex="-1">
        {page === 'overview' && <Overview live={live} camera={camera} />}
        {page === 'live' && <Live live={live} models={models} scenarioOptions={scenarioOptions} />}
        {page === 'simulation' && (
          <Suspense fallback={<p role="status">Loading comparison…</p>}>
            <ComparisonView requested={selected} models={models} />
          </Suspense>
        )}
        {page === 'history' && <History selected={selected} />}
        {page === 'experiments' && <Experiments />}
        {page === 'models' && <Models models={models} live={live} />}
        {page === 'ai' && <AILab live={live} />}
      </main>
      <footer>
        <span>Fill Lab　/　Simulated data{cloud && '　/　Station, controllers and model run in this browser'}</span>
        <span>
          {live.feed} · {time(live.station?.last_seen_at)} Asia/Taipei
        </span>
      </footer>
    </div>
  );
}
if (cloud) interceptDownloads();
createRoot(document.getElementById('root')).render(<App />);
