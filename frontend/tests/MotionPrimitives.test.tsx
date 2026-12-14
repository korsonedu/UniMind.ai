import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { render, screen, fireEvent, waitFor, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { LearningMemoryConnections } from '@/components/LearningMemoryConnections';
import { setLocale } from '@/i18n';
import api from '@/lib/api';
import { prefersReducedMotion } from '@/lib/motion';
import { OdometerNumber } from '@/components/ui/odometer-number';
import { SegmentedControl } from '@/components/ui/segmented-control';
import { SharedAccordion } from '@/components/ui/accordion';
import { InlineUndoBar } from '@/components/ui/inline-undo-bar';
import { MorphButton } from '@/components/ui/morph-button';
import { MarkdownCodeBlock } from '@/components/MarkdownContent';
import { WorkspaceTrail } from '@/components/WorkspaceTrail';

describe('Motion Primitives', () => {
  const originalReduceMotion = document.documentElement.dataset.reduceMotion;

  beforeEach(() => {
    delete document.documentElement.dataset.reduceMotion;
  });

  afterEach(() => {
    if (originalReduceMotion === undefined) {
      delete document.documentElement.dataset.reduceMotion;
    } else {
      document.documentElement.dataset.reduceMotion = originalReduceMotion;
    }
  });

  it('prefersReducedMotion respects html[data-reduce-motion="true"]', () => {
    document.documentElement.dataset.reduceMotion = 'false';
    expect(prefersReducedMotion()).toBe(false);

    document.documentElement.dataset.reduceMotion = 'true';
    expect(prefersReducedMotion()).toBe(true);
  });

  it('OdometerNumber exposes clean accessible text and hides stacked digit strips', () => {
    render(<OdometerNumber value={42} />);
    expect(screen.getByLabelText('42')).toBeTruthy();
    expect(screen.getByText('42')).toBeTruthy();
  });

  it('SegmentedControl switches active option and preserves group/radiogroup semantics', () => {
    const onChange = vi.fn();
    render(
      <SegmentedControl
        ariaLabel="练习偏好"
        roleMode="group"
        value="balanced"
        onChange={onChange}
        options={[
          { value: 'balanced', label: '均衡' },
          { value: 'new_first', label: '偏新题' },
          { value: 'review_first', label: '偏复习' },
        ]}
      />,
    );

    const balancedBtn = screen.getByRole('button', { name: '均衡' });
    const newBtn = screen.getByRole('button', { name: '偏新题' });
    expect(balancedBtn.getAttribute('aria-pressed')).toBe('true');
    expect(newBtn.getAttribute('aria-pressed')).toBe('false');

    fireEvent.click(newBtn);
    expect(onChange).toHaveBeenCalledWith('new_first');
  });

  it('SharedAccordion toggles open state cleanly', () => {
    render(
      <SharedAccordion
        defaultOpenId="q1"
        items={[
          { id: 'q1', trigger: '问题一', content: '答案一' },
          { id: 'q2', trigger: '问题二', content: '答案二' },
        ]}
      />,
    );

    const btn1 = screen.getByRole('button', { name: '问题一' });
    const btn2 = screen.getByRole('button', { name: '问题二' });
    expect(btn1.getAttribute('aria-expanded')).toBe('true');
    expect(btn2.getAttribute('aria-expanded')).toBe('false');

    fireEvent.click(btn2);
    expect(btn1.getAttribute('aria-expanded')).toBe('false');
    expect(btn2.getAttribute('aria-expanded')).toBe('true');
  });

  it('InlineUndoBar invokes undo and dismiss callbacks', () => {
    const onUndo = vi.fn();
    const onDismiss = vi.fn();
    render(
      <InlineUndoBar
        message="已移入回收站：微积分笔记"
        onUndo={onUndo}
        onDismiss={onDismiss}
      />,
    );

    expect(screen.getByRole('status').textContent).toContain('已移入回收站：微积分笔记');
    fireEvent.click(screen.getByRole('button', { name: '撤销' }));
    expect(onUndo).toHaveBeenCalledTimes(1);

    fireEvent.click(screen.getByRole('button', { name: '立即清除' }));
    expect(onDismiss).toHaveBeenCalledTimes(1);
  });

  it('MorphButton transitions through idle, loading, success, and error states', () => {
    const { rerender } = render(
      <MorphButton
        status="idle"
        idleLabel="保存"
        loadingLabel="保存中…"
        successLabel="已保存"
        errorLabel="重试"
      />,
    );
    const btn = screen.getByRole('button', { name: '保存' });
    expect((btn as HTMLButtonElement).disabled).toBe(false);

    rerender(
      <MorphButton
        status="loading"
        idleLabel="保存"
        loadingLabel="保存中…"
        successLabel="已保存"
        errorLabel="重试"
      />,
    );
    expect((screen.getByRole('button', { name: '保存中…' }) as HTMLButtonElement).disabled).toBe(true);

    rerender(
      <MorphButton
        status="success"
        idleLabel="保存"
        loadingLabel="保存中…"
        successLabel="已保存"
        errorLabel="重试"
      />,
    );
    expect(screen.getByRole('button', { name: '已保存' }).getAttribute('data-morph-status')).toBe('success');
  });

  it('MarkdownCodeBlock copies code and updates button state', async () => {
    const writeText = vi.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, 'clipboard', {
      value: { writeText },
      configurable: true,
    });

    render(
      <MarkdownCodeBlock>
        <code className="language-python">{'x = 1\nprint(x)'}</code>
      </MarkdownCodeBlock>,
    );

    const copyBtn = screen.getByRole('button', { name: /复制|Copy/i });
    fireEvent.click(copyBtn);
    expect(writeText).toHaveBeenCalledWith('x = 1\nprint(x)');
  });

  it('WorkspaceTrail collapses middle crumbs into an interactive ellipsis tree popover', () => {
    const onSelectMid = vi.fn();
    render(
      <MemoryRouter>
        <WorkspaceTrail
          title="错题巩固"
          crumbs={[
            { label: '笔记', to: '/notes' },
            { label: '大学理工科', onClick: onSelectMid },
            { label: '微积分上册', onClick: vi.fn() },
            { label: '第4章 积分', onClick: vi.fn() },
          ]}
        />
      </MemoryRouter>,
    );

    const trigger = screen.getByRole('button', { name: '展开上级路径' });
    expect(trigger).toBeTruthy();
    fireEvent.click(trigger);

    const midBtn = screen.getByRole('button', { name: '大学理工科' });
    fireEvent.click(midBtn);
    expect(onSelectMid).toHaveBeenCalledTimes(1);
  });
});

it('复制本地演示 MCP 凭证后可确认收起并移除凭证内容', async () => {
  setLocale('zh-CN');
  const sample = 'demo_motion_only_fictional_credential';
  const writeText = vi.fn().mockResolvedValue(undefined);
  const clipboard = Object.getOwnPropertyDescriptor(navigator, 'clipboard');
  const scrollIntoView = Object.getOwnPropertyDescriptor(HTMLElement.prototype, 'scrollIntoView');
  Object.defineProperty(HTMLElement.prototype, 'scrollIntoView', { configurable: true, value: vi.fn() });
  vi.stubGlobal('ResizeObserver', class { observe() {} unobserve() {} disconnect() {} });
  Object.defineProperty(navigator, 'clipboard', { configurable: true, value: { writeText } });
  const get = vi.spyOn(api, 'get').mockResolvedValue({ data: [] });
  const post = vi.spyOn(api, 'post').mockResolvedValue({ data: { token: sample } });
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const view = render(<QueryClientProvider client={client}><LearningMemoryConnections /></QueryClientProvider>);
  try {
    fireEvent.change(screen.getByLabelText('连接名称'), { target: { value: '本地动效验证' } });
    fireEvent.click(screen.getByRole('button', { name: '创建连接凭证', exact: true }));
    const issued = await screen.findByRole('region', { name: '一次性连接凭证' });
    fireEvent.click(within(issued).getByRole('button', { name: '复制 Bearer 凭证' }));
    expect(await within(issued).findByRole('button', { name: '已复制 Bearer 凭证' })).toBeTruthy();
    expect(writeText).toHaveBeenCalledWith(sample);
    fireEvent.click(within(issued).getByRole('button', { name: '我已保存，完成' }));
    expect(issued.querySelector('[data-vanished="true"]')).toBeTruthy();
    await waitFor(() => expect(screen.queryByRole('region', { name: '一次性连接凭证' })).toBeNull(), { timeout: 1800 });
  } finally {
    view.unmount();
    get.mockRestore();
    post.mockRestore();
    vi.unstubAllGlobals();
    if (scrollIntoView) Object.defineProperty(HTMLElement.prototype, 'scrollIntoView', scrollIntoView);
    else Reflect.deleteProperty(HTMLElement.prototype, 'scrollIntoView');
    if (clipboard) Object.defineProperty(navigator, 'clipboard', clipboard);
    else Reflect.deleteProperty(navigator, 'clipboard');
  }
});
