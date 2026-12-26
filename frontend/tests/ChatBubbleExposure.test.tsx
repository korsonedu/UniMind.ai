import { render } from '@testing-library/react';
import { expect, it, vi } from 'vitest';
import ChatBubble from '@/components/ChatBubble';
import { reportLearningExposure } from '@/lib/learningExposure';

vi.mock('@/lib/learningExposure', () => ({ reportLearningExposure: vi.fn() }));

it('带学回复进入可见区域后才报告呈现', () => {
  let notify!: (entries: { isIntersecting: boolean }[]) => void;
  vi.stubGlobal('IntersectionObserver', class {
    constructor(callback: typeof notify) { notify = callback; }
    observe() {}
    disconnect() {}
  });
  const view = render(<ChatBubble isUser={false} index={0}
    msg={{ id: 42, role: 'assistant', content: '请举例', metadata: { ulp: { revision: 1 } } }} />);
  try {
    notify([{ isIntersecting: false }]);
    expect(reportLearningExposure).not.toHaveBeenCalled();
    notify([{ isIntersecting: true }]);
    expect(reportLearningExposure).toHaveBeenCalledWith(42, 'ulp_reply');
  } finally {
    view.unmount();
    vi.unstubAllGlobals();
  }
});
