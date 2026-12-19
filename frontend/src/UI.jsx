import React, {useEffect, useRef, useState} from 'react';

// Paths and droplet mark from the supplied Fill Lab kit.
const paths = {
  grid: 'M3 3h7v7H3zM14 3h7v7h-7zM3 14h7v7H3zM14 14h7v7h-7z',
  info: 'M12 3a9 9 0 1 0 .01 0M12 11v6m0-10v.3',
  reset: 'M4 4v6h6M4 10a8 8 0 1 1 1 7',
  expand: 'M4 9V4h5M15 4h5v5M4 15v5h5m6 0h5v-5',
  arrow: 'M4 12h16m-6-6 6 6-6 6',
  tune: 'M3 7h18M3 17h18M8 4v6m8 4v6',
  logo: 'M12 2Q4 11 4 15A8 8 0 0 0 20 15Q20 11 12 2ZM5 15h14',
};
export function Icon({name}) {
  return (
    <svg
      viewBox="0 0 24 24"
      stroke="currentColor"
      strokeWidth={name === 'logo' ? 3 : 1.8}
      strokeLinecap="round"
      strokeLinejoin="round"
      fill="none"
      aria-hidden="true"
    >
      <path d={paths[name]} />
    </svg>
  );
}
export function Action({icon, title, className = '', ...props}) {
  return (
    <button type="button" className={'round ' + className} aria-label={title} title={title} {...props}>
      <Icon name={icon} />
    </button>
  );
}
export function PageTitle({children, tools}) {
  return (
    <div className="page-intro">
      <h1>
        <span className="kicker">
          LAB 01 <em>//</em>
        </span>{' '}
        {children}
      </h1>
      {tools}
    </div>
  );
}
// "2 · Fixing …" renders a numbered step tag; screen readers still hear the original title.
function Heading({title}) {
  const step = typeof title === 'string' && title.match(/^(\d+) · (.+)$/);
  if (!step) return title;
  return (
    <>
      <span className="step" aria-hidden="true">
        {step[1].padStart(2, '0')}
      </span>
      <span className="sr-only">{step[1]} · </span>
      {step[2]}
    </>
  );
}
export function Panel({title, tools, children, className = ''}) {
  return (
    <section className={'panel ' + className}>
      {title && (
        <header className="section-heading">
          <h2>
            <Heading title={title} />
          </h2>
          {tools}
        </header>
      )}
      {children}
    </section>
  );
}
export function Dialog({title, close, children}) {
  const ref = useRef(null);
  useEffect(() => {
    ref.current.showModal();
  }, []);
  return (
    <dialog
      ref={ref}
      aria-label={title}
      onClose={close}
      onClick={(e) => {
        if (e.target === ref.current) close();
      }}
    >
      <div className="dialog-body">
        <header className="section-heading">
          <h2>{title}</h2>
          <button onClick={close}>Close</button>
        </header>
        {children}
      </div>
    </dialog>
  );
}

// CSS expansion keeps the controls usable on browsers without the Fullscreen API.
export function useExpand() {
  const ref = useRef(null);
  const [expanded, set] = useState(false);
  useEffect(() => {
    const change = () => {
      if (!document.fullscreenElement) set(false);
    };
    const key = (e) => {
      if (e.key === 'Escape') set(false);
    };
    document.addEventListener('fullscreenchange', change);
    document.addEventListener('keydown', key);
    return () => {
      document.removeEventListener('fullscreenchange', change);
      document.removeEventListener('keydown', key);
    };
  }, []);
  function toggle() {
    if (expanded && document.fullscreenElement) document.exitFullscreen().catch(() => {});
    if (!expanded) ref.current?.requestFullscreen?.().catch(() => {});
    set(!expanded);
  }
  return {ref, expanded, toggle};
}
