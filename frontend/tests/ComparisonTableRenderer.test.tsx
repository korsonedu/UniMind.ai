import { cleanup, render, screen, within } from '@testing-library/react';
import { afterEach, describe, expect, it } from 'vitest';
import { InlineVisualCard } from '@/components/InlineVisualCard';

const currencyColumns = ['银币（法定高估）', '金币（法定低估）'];
const currencyValues = ['1:15（法定高估）', '1:15（法定低估）'];
const title = '复本位制下的两种货币';

function renderComparison(payload: Record<string, unknown>) {
  render(<InlineVisualCard visual={{
    type: 'comparison_table',
    payload: { title, ...payload },
  }} />);
}

function expectComparisonRow(headings: string[], dimension: string, cells: string[]) {
  const table = within(screen.getByRole('table'));
  expect(table.getAllByRole('columnheader').map(header => header.textContent)).toEqual(headings);
  const row = within(table.getByRole('row', { name: new RegExp(dimension) }));
  expect(row.getAllByRole('rowheader').map(header => header.textContent)).toEqual([dimension]);
  expect(row.getAllByRole('cell').map(cell => cell.textContent)).toEqual(cells);
}

afterEach(cleanup);

describe('微课对比表', () => {
  it('按原列渲染数组行并保留已有的比较维度表头', () => {
    const columns = ['比较维度', ...currencyColumns];
    renderComparison({
      columns,
      rows: [
        ['法定比价', ...currencyValues],
        ['支付选择', '优先花银币', '留存或熔化'],
      ],
    });

    expectComparisonRow(columns, '法定比价', currencyValues);
    expectComparisonRow(columns, '支付选择', ['优先花银币', '留存或熔化']);
  });

  it.each([
    { name: 'label 和 headers 已含维度列', key: 'label', firstColumn: '维度' },
    { name: 'dimension 且 headers 只含数据列', key: 'dimension', firstColumn: undefined },
  ])('支持使用 $name 的 values 对象行', ({ key, firstColumn }) => {
    renderComparison({
      headers: firstColumn ? [firstColumn, ...currencyColumns] : currencyColumns,
      rows: [{ [key]: '法定比价', values: currencyValues }],
    });

    expectComparisonRow([firstColumn ?? '对比维度', ...currencyColumns], '法定比价', currencyValues);
  });

  it.each(['比较维度', '对比维度'])('按表头名读取以 %s 为首列的对象行', dimensionColumn => {
    const columns = [dimensionColumn, ...currencyColumns];
    renderComparison({
      columns,
      rows: [{
        [currencyColumns[1]]: currencyValues[1],
        [dimensionColumn]: '法定比价',
        [currencyColumns[0]]: currencyValues[0],
      }],
    });

    expectComparisonRow(columns, '法定比价', currencyValues);
  });

  it('保留历史 dimension 和 cells 对象行中的防坑提示', () => {
    renderComparison({
      columns: currencyColumns,
      rows: [{
        dimension: '法定比价',
        cells: currencyValues,
        pitfall: '区分市场价和法定价',
      }],
    });

    expectComparisonRow(
      ['对比维度', ...currencyColumns, '⚠️ 易混防坑'],
      '法定比价',
      [...currencyValues, '区分市场价和法定价'],
    );
  });

  it('保留有数据的旧表格并去掉填充在末尾的破折号', () => {
    const columns = ['比较维度', ...currencyColumns];
    renderComparison({
      columns,
      rows: [{ dimension: '法定比价', cells: [...currencyValues, '—'] }],
    });

    expectComparisonRow(columns, '法定比价', currencyValues);
  });

  it('占有独立数据列时保留 Species 表头', () => {
    const columns = ['Species', 'Result'];
    renderComparison({
      columns,
      rows: [{ dimension: 'Sample 1', cells: ['Bromide', 'Second order'] }],
    });

    expectComparisonRow(['对比维度', ...columns], 'Sample 1', ['Bromide', 'Second order']);
  });

  it.each([
    {
      format: '数组行',
      rows: [
        ['法定比价', '—', '  '],
        ['市场比价', null, ' — '],
      ],
    },
    {
      format: '旧版示例预览的对象行',
      rows: [{ dimension: '法定比价', cells: ['—', '—', '—'] }],
    },
  ])('$format 的数据格均为空时隐藏表格', ({ rows }) => {
    renderComparison({ columns: ['比较维度', ...currencyColumns], rows });

    expect(screen.queryByRole('table')).toBeNull();
    expect(screen.queryByRole('region', { name: title })).toBeNull();
  });

  it('仍有有效数据时保留表格及相应列位置', () => {
    const columns = ['比较维度', ...currencyColumns];
    renderComparison({
      columns,
      rows: [['支付选择', '优先花银币', '—']],
    });

    expectComparisonRow(columns, '支付选择', ['优先花银币', '—']);
  });
});
