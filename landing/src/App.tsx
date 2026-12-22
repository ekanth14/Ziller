import React, { lazy, Suspense, useEffect, useState } from 'react';
import { PAGES, SITE, routeFor, type Route } from './lib/pages';

// Each page is its own download, so a phone does not fetch the desktop page and its animation library.
const DesktopHome = lazy(() => import('./components/DesktopHome'));
const MobileHome = lazy(() => import('./components/MobileHome'));
const StandalonePage = lazy(() => import('./components/StandalonePage'));

// The second part keeps a phone on the phone page when it is turned sideways, so a half-filled form is not lost.
const PHONE = '(max-width: 767px), (max-height: 500px) and (pointer: coarse)';

export const App: React.FC = () => {
  const [route, setRoute] = useState<Route>(() => routeFor(window.location.pathname));
  const [isPhone, setIsPhone] = useState(() => window.matchMedia(PHONE).matches);

  useEffect(() => {
    const query = window.matchMedia(PHONE);
    const onChange = () => setIsPhone(query.matches);
    const onHistory = () => setRoute(routeFor(window.location.pathname));
    query.addEventListener('change', onChange);
    window.addEventListener('popstate', onHistory);
    return () => {
      query.removeEventListener('change', onChange);
      window.removeEventListener('popstate', onHistory);
    };
  }, []);

  useEffect(() => {
    document.title = PAGES[route].title;
    document.querySelector('link[rel="canonical"]')?.setAttribute('href', SITE + PAGES[route].path);
  }, [route]);

  const goHome = (event: React.MouseEvent) => {
    if (event.ctrlKey || event.metaKey || event.shiftKey) return; // let the browser open a new tab or window
    event.preventDefault();
    window.history.pushState({}, '', '/');
    setRoute('home');
    window.scrollTo(0, 0);
  };

  return (
    <Suspense fallback={<div className="min-h-screen bg-[#050505]" />}>
      {route !== 'home' ? <StandalonePage page={route} onHome={goHome} /> : isPhone ? <MobileHome /> : <DesktopHome />}
    </Suspense>
  );
};

export default App;
