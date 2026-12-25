// @vitest-environment jsdom
import React from 'react';
import { describe, it, expect, vi, afterEach } from 'vitest';
import { render, screen, fireEvent, cleanup } from '@testing-library/react';
import { CrudModal } from './CrudModal';

afterEach(cleanup);

describe('CrudModal', () => {
  it('renders nothing when closed and renders accessible dialog when open', () => {
    const onClose = vi.fn();
    const { rerender } = render( <CrudModal open={false} onClose={onClose} title="Edit Item" language="en"> <div>Body</div> </CrudModal>, );
    expect(screen.queryByRole('dialog')).toBeNull();
    rerender( <CrudModal open onClose={onClose} title="Edit Item" language="en" onSubmit={vi.fn()}> <div>Body</div> </CrudModal>,);
    expect(screen.getByRole('dialog')).toBeTruthy();
    expect(screen.getByText('Edit Item')).toBeTruthy();
  });
  it('guards against discarding unsaved changes when isDirty is true', () => {
    const onClose = vi.fn();
    render( <CrudModal open isDirty onClose={onClose} title="Dirty Modal" language="en" onSubmit={vi.fn()}> <input aria-label="Name" defaultValue="abc" /> </CrudModal>,);
    fireEvent.click(screen.getByRole('button', { name: 'Cancel' }));
    expect(onClose).not.toHaveBeenCalled();
    expect(screen.getByRole('alert').textContent).toContain('unsaved changes');
    fireEvent.click(screen.getByRole('button', { name: 'Discard' }));
    expect(onClose).toHaveBeenCalledTimes(1);
  });
  it('displays inline error banner and submits on form submit', () => {
    const onSubmit = vi.fn();
    render( <CrudModal open onClose={vi.fn()} title="Create Policy" language="en" error={new Error('Duplicate name')} onSubmit={onSubmit} > <div>Fields</div> </CrudModal>,);
    expect(screen.getByRole('alert').textContent).toContain('Duplicate name');
    fireEvent.click(screen.getByRole('button', { name: 'Save' }));
    expect(onSubmit).toHaveBeenCalledTimes(1);
  });
});

