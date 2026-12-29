// @vitest-environment jsdom
import React from 'react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { MobileBottomSheet } from './MobileBottomSheet';
import { MobileCard, MobileCardField, MobileCardList } from './MobileCardList';

afterEach(() => {
  cleanup();
  document.body.style.overflow = '';
});

describe('MobileBottomSheet', () => {
  it('renders nothing when closed and renders dialog with title/subtitle/body when open', () => {
    const onClose = vi.fn();
    const { rerender } = render(
      <MobileBottomSheet open={false} onClose={onClose} title="Filter Sheet">
        <div>Sheet body</div>
      </MobileBottomSheet>,
    );
    expect(screen.queryByRole('dialog')).toBeNull();
    expect(document.body.style.overflow).toBe('');

    rerender(
      <MobileBottomSheet open onClose={onClose} title="Filter Sheet" subtitle="Refine results">
        <div>Sheet body</div>
      </MobileBottomSheet>,
    );
    expect(screen.getByRole('dialog')).toBeTruthy();
    expect(screen.getByText('Filter Sheet')).toBeTruthy();
    expect(screen.getByText('Refine results')).toBeTruthy();
    expect(screen.getByText('Sheet body')).toBeTruthy();
    expect(document.body.style.overflow).toBe('hidden');
  });

  it('closes on backdrop click, close button click, and Escape key, restoring body scroll', () => {
    const onClose = vi.fn();
    const { unmount } = render(
      <MobileBottomSheet open onClose={onClose} title="Actions" closeLabel="Close">
        <div>Content</div>
      </MobileBottomSheet>,
    );
    expect(document.body.style.overflow).toBe('hidden');

    fireEvent.click(screen.getByTestId('mobile-bottom-sheet-backdrop'));
    expect(onClose).toHaveBeenCalledTimes(1);

    fireEvent.click(screen.getByRole('button', { name: 'Close' }));
    expect(onClose).toHaveBeenCalledTimes(2);

    fireEvent.keyDown(document, { key: 'Escape' });
    expect(onClose).toHaveBeenCalledTimes(3);

    unmount();
    expect(document.body.style.overflow).toBe('');
  });

  it('renders optional footer and supports fullScreen variant', () => {
    render(
      <MobileBottomSheet
        open
        fullScreen
        onClose={vi.fn()}
        title="Full Screen Sheet"
        footer={<button type="button">Apply</button>}
      >
        <div>Body content</div>
      </MobileBottomSheet>,
    );
    const dialog = screen.getByRole('dialog');
    expect(dialog.className).toContain('h-[100dvh]');
    expect(dialog.className).toContain('pt-[env(safe-area-inset-top,0px)]');
    expect(screen.getByRole('button', { name: 'Apply' })).toBeTruthy();
  });
});

describe('MobileCardList primitives', () => {
  it('renders card header, badge, fields, actions, and handles card click without bubbling action clicks', () => {
    const onCardClick = vi.fn();
    const onActionClick = vi.fn();
    render(
      <MobileCardList>
        <MobileCard
          title="core-sw-01"
          subtitle="10.0.0.1"
          badge={<span>Online</span>}
          onClick={onCardClick}
          actions={<button type="button" onClick={onActionClick}>Details</button>}
        >
          <MobileCardField label="Vendor" value="Cisco" />
        </MobileCard>
      </MobileCardList>,
    );
    expect(screen.getByText('core-sw-01')).toBeTruthy();
    expect(screen.getByText('10.0.0.1')).toBeTruthy();
    expect(screen.getByText('Online')).toBeTruthy();
    expect(screen.getByText('Vendor')).toBeTruthy();
    expect(screen.getByText('Cisco')).toBeTruthy();

    fireEvent.click(screen.getByRole('button', { name: 'Details' }));
    expect(onActionClick).toHaveBeenCalledTimes(1);
    expect(onCardClick).not.toHaveBeenCalled();

    fireEvent.click(screen.getByText('core-sw-01'));
    expect(onCardClick).toHaveBeenCalledTimes(1);
  });
});
