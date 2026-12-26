import type { HTMLAttributes } from 'react';
import { cva, type VariantProps } from 'class-variance-authority';

import { cn } from '../../lib/utils';

const badgeVariants = cva('inline-flex items-center rounded-[2px] px-2 py-0.5 text-xs font-medium transition-colors', {
  variants: {
    variant: {
      default: 'bg-[#2c261d] text-[#fbf7ed] dark:bg-[#ece4d3] dark:text-[#26221c]',
      secondary: 'bg-[var(--paper-subtle)] text-[var(--ink-soft)] ring-1 ring-inset ring-[var(--paper-border)]',
      accent:
        'bg-brand-50 text-brand-700 ring-1 ring-inset ring-brand-200 dark:bg-brand-500/15 dark:text-brand-300 dark:ring-brand-500/25',
      success:
        'bg-emerald-50 text-emerald-700 ring-1 ring-inset ring-emerald-200 dark:bg-emerald-500/15 dark:text-emerald-300 dark:ring-emerald-500/25',
      warning:
        'bg-rose-50 text-rose-700 ring-1 ring-inset ring-rose-200 dark:bg-rose-500/15 dark:text-rose-300 dark:ring-rose-500/25',
    },
  },
  defaultVariants: {
    variant: 'secondary',
  },
});

export interface BadgeProps extends HTMLAttributes<HTMLDivElement>, VariantProps<typeof badgeVariants> {}

export function Badge({ className, variant, ...props }: BadgeProps) {
  return <div className={cn(badgeVariants({ variant }), className)} {...props} />;
}
