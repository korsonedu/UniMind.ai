import React from 'react';
import { MarkdownContent } from '@/components/MarkdownContent';

export interface ComparisonTableRow {
  dimension: string;
  cells: string[];
  pitfall?: string;
}

export interface ComparisonTablePayload {
  title: string;
  subtitle?: string;
  columns: string[];
  rows: ComparisonTableRow[];
}

const dimensionHeaders = new Set([
  '对比维度', '比较维度', '维度', '对比项目', '比较项目',
  'dimension', 'comparison dimension', 'criterion', 'criteria', 'test', 'species',
  "student's step", 'student’s step',
]);

export const ComparisonTableRenderer: React.FC<{ payload: ComparisonTablePayload }> = ({ payload }) => {
  const headers = Array.isArray(payload?.columns) ? payload.columns : [];
  const rows = Array.isArray(payload?.rows) ? payload.rows : [];
  if (!headers.length || !rows.length) return null;
  const rowsMatch = (width: number) => rows.every(row => Array.isArray(row?.cells) && row.cells.length === width);
  // Older tool results may include the dimension header alongside the data headers.
  const columns = typeof headers[0] === 'string' && dimensionHeaders.has(headers[0].trim().toLowerCase())
    && rowsMatch(headers.length - 1)
    ? headers.slice(1)
    : headers;
  if (!columns.length || !rowsMatch(columns.length)) return null;
  const hasPitfall = rows.some(row => Boolean(row.pitfall?.trim()));

  return (
    <div className="um-comparison-table">
      <div className="um-visual-heading">
        {payload.title && <h3>{payload.title}</h3>}
        {payload.subtitle && <p>{payload.subtitle}</p>}
      </div>
      <div className="um-comparison-scroll">
        <table>
          <thead>
            <tr>
              <th scope="col">对比维度</th>
              {columns.map((col, index) => (
                <th key={index} scope="col">{col}</th>
              ))}
              {hasPitfall && <th scope="col">⚠️ 易混防坑</th>}
            </tr>
          </thead>
          <tbody>
            {rows.map((row, rowIndex) => (
              <tr key={rowIndex}>
                <th scope="row">{row.dimension}</th>
                {row.cells.map((cell, colIndex) => (
                  <td key={colIndex}>
                    <MarkdownContent
                      content={cell}
                      className="prose prose-sm max-w-none dark:prose-invert"
                    />
                  </td>
                ))}
                {hasPitfall && (
                  <td className="um-comparison-pitfall">
                    {row.pitfall ? <span className="um-comparison-pitfall-chip">{row.pitfall}</span> : '—'}
                  </td>
                )}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
};
