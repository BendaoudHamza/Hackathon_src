import type { ComponentProps } from 'react'
import { Slot } from '@radix-ui/react-slot'
import { cva, type VariantProps } from 'class-variance-authority'
import { cn } from '@/lib/utils'

const buttonVariants = cva('button', {
  variants: { variant: { primary: 'primary', secondary: 'secondary', ghost: 'ghost', danger: 'danger' } },
  defaultVariants: { variant: 'primary' },
})

type ButtonProps = ComponentProps<'button'> & VariantProps<typeof buttonVariants> & { asChild?: boolean }

export function Button({ className, variant, asChild, type = 'button', ...props }: ButtonProps) {
  if (asChild) return <Slot className={cn(buttonVariants({ variant }), className)} {...props} />
  return <button type={type} className={cn(buttonVariants({ variant }), className)} {...props} />
}
