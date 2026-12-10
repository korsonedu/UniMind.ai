import { ArrowUpRight, Play } from '@phosphor-icons/react';
import { Link } from 'react-router-dom';

export function WorkbenchPlaybackLink({ href, children }: { href: string; children: React.ReactNode }) {
  const content = <><Play size={13} weight="fill" aria-hidden />{children}</>;
  return href.startsWith('/')
    ? <Link className="um-wb-play" to={href}>{content}</Link>
    : <a className="um-wb-play" href={href} target="_blank" rel="noopener noreferrer">{content}<ArrowUpRight size={12} aria-hidden /></a>;
}
