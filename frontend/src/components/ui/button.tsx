import * as React from 'react';
import { Slot } from '@radix-ui/react-slot';
import { cva, type VariantProps } from 'class-variance-authority';

import { cn } from '../../lib/utils';

const buttonVariants = cva(
  'inline-flex items-center justify-center gap-2 whitespace-nowrap rounded-[3px] text-sm font-medium transition-[color,background-color,border-color,box-shadow,transform] duration-150 active:translate-y-px focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-brand-500/40 focus-visible:ring-offset-1 disabled:pointer-events-none disabled:opacity-50 [&_svg]:pointer-events-none [&_svg]:size-4 [&_svg]:shrink-0',
  {
    variants: {
      variant: {
        default:
          'bg-[#2c261d] text-[#fbf7ed] shadow-[2px_2px_0_#d5c8b0] hover:bg-[#403729] dark:bg-[#ece4d3] dark:text-[#26221c] dark:shadow-[2px_2px_0_#0f0d0a] dark:hover:bg-[#fbf7ed]',
        secondary:
          'bg-[var(--paper-subtle)] text-[var(--ink-soft)] hover:bg-[var(--paper-border)] hover:text-[var(--ink)]',
        outline:
          'border border-[var(--paper-border-strong)] bg-[var(--paper-bg)] text-[var(--ink-soft)] hover:bg-[var(--paper-subtle)] hover:text-[var(--ink)]',
        ghost: 'bg-transparent text-[var(--ink-soft)] hover:bg-[var(--paper-subtle)] hover:text-[var(--ink)]',
        accent:
          'bg-brand-500 text-[var(--brand-contrast)] shadow-[2px_2px_0_#2c261d] hover:bg-brand-400 dark:shadow-[2px_2px_0_#0f0d0a]',
      },
      size: {
        default: 'h-10 px-4',
        sm: 'h-8 px-3 text-xs',
        lg: 'h-11 px-5 text-sm',
        icon: 'size-10 rounded-[3px]',
      },
    },
    defaultVariants: {
      variant: 'default',
      size: 'default',
    },
  },
);

export interface ButtonProps
  extends React.ButtonHTMLAttributes<HTMLButtonElement>, VariantProps<typeof buttonVariants> {
  asChild?: boolean;
}

const Button = React.forwardRef<HTMLButtonElement, ButtonProps>(
  ({ className, variant, size, asChild = false, ...props }, ref) => {
    const Comp = asChild ? Slot : 'button';
    return <Comp className={cn(buttonVariants({ variant, size, className }))} ref={ref} {...props} />;
  },
);
Button.displayName = 'Button';

export { Button, buttonVariants };
