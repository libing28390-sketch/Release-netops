// @vitest-environment jsdom
import React from 'react';
import { describe, it, expect, vi, afterEach } from 'vitest';
import { render, screen, fireEvent, cleanup } from '@testing-library/react';
import { VirtualDataTable, type VirtualColumnDef } from './VirtualDataTable';

afterEach(cleanup);

interface RowItem { id: number; name: string; score: number;}

const columns: VirtualColumnDef<RowItem>[] = [
  { key: 'name', header: 'Name', sortable: true, renderCell: (r) => r.name },
  { key: 'score', header: 'Score', sortable: true, align: 'right', renderCell: (r) => r.score },
];

describe('VirtualDataTable', () => {
  it('virtualizes large datasets to O(viewport) DOM rows instead of rendering all 2000 rows', () => {
    const rows: RowItem[] = Array.from({ length: 2000 }, (_, i) => ({
      id: i + 1,
      name: `device-${i + 1}`,
      score: i,
    }));
    render( <VirtualDataTable rows={rows} columns={columns} getRowKey={(r) => r.id} language="en" maxHeight={400} estimateRowHeight={40} />,);
    const renderedDataRows = document.querySelectorAll('tbody tr[data-index]');
    expect(renderedDataRows.length).toBeGreaterThan(0);
    expect(renderedDataRows.length).toBeLessThan(60);
  });
  it('supports client-side sorting, selection bulkActions, and fail-closed error banner', () => {
    const rows: RowItem[] = [ { id: 1, name: 'zeta', score: 10 }, { id: 2, name: 'alpha', score: 30 }, ];
    const onRetry = vi.fn();
    render(
      <VirtualDataTable
        rows={rows}
        columns={columns}
        getRowKey={(r) => r.id}
        language="en"
        selectable
        bulkActions={(selected) => <button type="button">Delete {selected.length}</button>}
        error={new Error('Load failed')}
        onRetry={onRetry}
      />,
    );
    expect(screen.getByRole('alert').textContent).toContain('Load failed');
    fireEvent.click(screen.getByRole('button', { name: 'Retry' }));
    expect(onRetry).toHaveBeenCalledTimes(1);
    // Sort by Name ascending -> alpha before zeta
    fireEvent.click(screen.getByRole('button', { name: 'Name' }));
    const cellsAfterSort = Array.from(document.querySelectorAll('tbody tr[data-index] td:nth-child(2)')).map((td) => td.textContent);
    expect(cellsAfterSort).toEqual(['alpha', 'zeta']);
    // Select all -> shows bulk action bar
    fireEvent.click(screen.getByLabelText('Select all'));
    expect(screen.getByRole('button', { name: 'Delete 2' })).toBeTruthy();
  });
  it('does not fire spurious onSearchChange on mount or parent rerender with inline props', async () => {
    vi.useFakeTimers();
    const onSearch = vi.fn();
    const rows: RowItem[] = [{ id: 1, name: 'sw-01', score: 99 }];
    const Harness: React.FC<{ tick: number }> = ({ tick }) => (
      <div data-tick={tick}>
        <VirtualDataTable
          rows={rows}
          columns={[{ key: 'name', header: 'Name', renderCell: (r) => r.name }, { key: 'score', header: 'Score', renderCell: (r) => r.score },]}
          getRowKey={(r) => r.id}
          language="en"
          searchDebounceMs={100}
          onSearchChange={(q) => onSearch(q)}
        />
      </div>
    );
    const { rerender } = render(<Harness tick={1} />);
    vi.advanceTimersByTime(300);
    rerender(<Harness tick={2} />);
    vi.advanceTimersByTime(300);
    expect(onSearch).not.toHaveBeenCalled();
    fireEvent.change(screen.getByRole('searchbox'), { target: { value: 'sw' } });
    vi.advanceTimersByTime(150);
    expect(onSearch).toHaveBeenCalledTimes(1);
    expect(onSearch).toHaveBeenCalledWith('sw');
    vi.useRealTimers();
  });
});

