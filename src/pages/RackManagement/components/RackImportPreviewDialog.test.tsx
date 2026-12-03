import React, { useState } from 'react';
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { RackImportPreviewDialog, type RackImportPreviewRow } from './RackImportPreviewDialog';

const rows: RackImportPreviewRow[] = [
  {
    row: 4,
    name: 'EDGE-01',
    site_name: 'Harbor DC',
    location_path: 'Harbor DC / Building A / 2F / Network Room',
    created_spaces: ['Harbor DC / Building A', 'Harbor DC / Building A / 2F', 'Harbor DC / Building A / 2F / Network Room'],
  },
  {
    row: 7,
    name: 'EDGE-02',
    site_name: 'Harbor DC',
    location_path: '',
    created_spaces: [],
  },
];

const DialogHarness: React.FC<{ onConfirm?: () => void }> = ({ onConfirm = vi.fn() }) => {
  const [isOpen, setIsOpen] = useState(false);
  return (
    <>
      <button type="button" onClick={() => setIsOpen(true)}>Import racks</button>
      <RackImportPreviewDialog
        isOpen={isOpen}
        rows={rows}
        language="en"
        saving={false}
        onClose={() => setIsOpen(false)}
        onConfirm={onConfirm}
      />
    </>
  );
};

describe('RackImportPreviewDialog', () => {
  afterEach(() => cleanup());

  it('shows the real workbook row, server target path, created spaces, and legacy unassigned row', async () => {
    render(<DialogHarness />);
    const opener = screen.getByRole('button', { name: 'Import racks' });
    opener.focus();
    fireEvent.click(opener);

    const dialog = await screen.findByRole('dialog', { name: 'Confirm Rack and Space Import' });
    const table = within(dialog).getByRole('table', { name: 'Rack target locations and new spaces by workbook row' });
    expect(within(table).getByText('4')).toBeTruthy();
    expect(within(table).getByText('7')).toBeTruthy();
    expect(within(table).getByRole('cell', { name: 'Harbor DC / Building A / 2F / Network Room', exact: true })).toBeTruthy();
    expect(within(table).getByText('Harbor DC / Building A / 2F')).toBeTruthy();
    expect(within(table).getByText('Unassigned (no location)')).toBeTruthy();
    await waitFor(() => expect(document.activeElement).toBe(within(dialog).getByRole('button', { name: 'Cancel' })));

    fireEvent.keyDown(document, { key: 'Escape' });
    await waitFor(() => expect(screen.queryByRole('dialog', { name: 'Confirm Rack and Space Import' })).toBeNull());
    await waitFor(() => expect(document.activeElement).toBe(opener));
  });

  it('reports server errors and disables confirmation while importing', () => {
    const onConfirm = vi.fn();
    render(
      <RackImportPreviewDialog
        isOpen
        rows={rows}
        language="en"
        saving
        error="You do not have permission to import racks."
        onClose={vi.fn()}
        onConfirm={onConfirm}
      />,
    );

    const dialog = screen.getByRole('dialog', { name: 'Confirm Rack and Space Import' });
    expect(within(dialog).getByRole('alert').textContent).toContain('permission');
    const confirm = within(dialog).getByRole('button', { name: 'Importing…' });
    expect((confirm as HTMLButtonElement).disabled).toBe(true);
    fireEvent.keyDown(document, { key: 'Escape' });
    expect(screen.getByRole('dialog', { name: 'Confirm Rack and Space Import' })).toBe(dialog);
    expect(onConfirm).not.toHaveBeenCalled();
  });
});
