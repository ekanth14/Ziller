import { useEffect } from 'react';

/** Scrolls to the section named in the address (such as /#faq) once the page has rendered. */
export function useHashScroll() {
  useEffect(() => {
    // getElementById, unlike querySelector, does not throw on a hash that is not a valid selector.
    const target = document.getElementById(window.location.hash.slice(1));
    if (!target) return;
    const timer = setTimeout(() => target.scrollIntoView(), 150);
    return () => clearTimeout(timer);
  }, []);
}
