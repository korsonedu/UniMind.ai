import React from 'react';
import { MarkdownContent } from '@/components/MarkdownContent';
import { normalizeComparisonTable } from './comparisonTableData';

export const ComparisonTableRenderer: React.FC<{ payload: unknown }> = ({ payload }) => {
  const table = normalizeComparisonTable(payload);
  if (!table) return null;
  const { title, subtitle, dimensionHeader, columns, rows } = table;
  const hasPitfall = rows.some(row => row.pitfall);

  return (
    <div className="um-comparison-table">
      <div className="um-visual-heading">
        {title && <h3>{title}</h3>}
        {subtitle && <p>{subtitle}</p>}
      </div>
      <div className="um-comparison-scroll">
        <table>
          <thead>
            <tr>
              <th scope="col">{dimensionHeader}</th>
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
