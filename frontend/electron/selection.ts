export function selectionEnabled(preferences: { floatingAssistant?: boolean; floatingSelectionBar?: boolean }) {
  return preferences.floatingAssistant === true && preferences.floatingSelectionBar === true;
}

export function nativeSelectionEnabled(platform: string, enabled: boolean, accessibility: boolean) {
  return platform === 'darwin' && enabled && accessibility;
}

export function selectionText(value: unknown) {
  if (typeof value !== 'string') return '';
  const text = value.trim().slice(0, 4000);
  return [...text].length >= 2 ? text : '';
}

type Point = { x: number; y: number };
type Bounds = Point & { width: number; height: number };

export function selectionGesture(start: Point, end: Point, clicks: number) {
  return clicks >= 2 || Math.hypot(end.x - start.x, end.y - start.y) >= 4;
}

export function selectionBarPosition(point: Point, workArea: Bounds, width: number, height: number) {
  const margin = 8;
  const below = point.y + 10 - margin;
  const bottom = workArea.y + workArea.height;
  const y = below + height <= bottom ? below : point.y - 10 + margin - height;
  return {
    x: Math.max(workArea.x, Math.min(point.x - width / 2, workArea.x + workArea.width - width)),
    y: Math.max(workArea.y, Math.min(y, bottom - height)),
  };
}
