import { useState, useEffect } from 'react';

interface UseTypewriterOptions {
  words: string[];
  typingSpeed?: number;
  deletingSpeed?: number;
  pauseDuration?: number;
  enabled?: boolean;
}

export function useTypewriter({
  words,
  typingSpeed = 80,
  deletingSpeed = 40,
  pauseDuration = 2000,
  enabled = true,
}: UseTypewriterOptions) {
  const [text, setText] = useState('');

  useEffect(() => {
    if (!enabled || words.length === 0) return;
    const phrases = words.map(word => Array.from(word));
    let index = 0;
    let length = 0;
    let deleting = false;

    const tick = () => {
      const phrase = phrases[index];
      length += deleting ? -1 : 1;
      setText(phrase.slice(0, length).join(''));

      if (!deleting && length >= phrase.length) {
        deleting = true;
        timeout = setTimeout(tick, pauseDuration);
        return;
      }
      if (deleting && length === 0) {
        deleting = false;
        index = (index + 1) % phrases.length;
      }
      timeout = setTimeout(tick, deleting ? deletingSpeed : typingSpeed);
    };

    let timeout = setTimeout(tick, typingSpeed);
    return () => clearTimeout(timeout);
  }, [enabled, words, typingSpeed, deletingSpeed, pauseDuration]);

  return enabled ? text : '';
}
