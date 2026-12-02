import { useSyncExternalStore } from 'react';
import { isNativePlatform } from './serverConfig';

const phoneMedia = window.matchMedia('(max-width: 767px) and (any-pointer: coarse)');

function isPhoneUi() {
  return !window.unimindDesktop && (isNativePlatform() || phoneMedia.matches);
}

function subscribe(update: () => void) {
  phoneMedia.addEventListener('change', update);
  return () => phoneMedia.removeEventListener('change', update);
}

export function initializePhoneUi() {
  const sync = () => document.documentElement.classList.toggle('um-phone-ui', isPhoneUi());
  sync();
  subscribe(sync);
}

export function usePhoneUi() {
  return useSyncExternalStore(subscribe, isPhoneUi);
}
