import * as React from "react"
import { Check } from "@phosphor-icons/react"
import { cn } from "@/lib/utils"

const Checkbox = React.forwardRef<
  HTMLButtonElement,
  React.ButtonHTMLAttributes<HTMLButtonElement> & { checked?: boolean; onCheckedChange?: (checked: boolean) => void }
>(({ className, checked = false, onCheckedChange, ...props }, ref) => {
  return (
    <button
      type="button"
      role="checkbox"
      aria-checked={checked}
      data-state={checked ? "checked" : "unchecked"}
      ref={ref}
      onClick={() => onCheckedChange?.(!checked)}
      className={cn(
        "um-checkbox peer flex h-4 w-4 shrink-0 items-center justify-center rounded-sm border border-primary bg-transparent ring-offset-background focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2 disabled:cursor-not-allowed disabled:opacity-50 data-[state=checked]:bg-primary data-[state=checked]:text-primary-foreground",
        className
      )}
      {...props}
    >
      {checked && <Check className="um-checkbox-mark h-3 w-3" weight="bold" aria-hidden="true" />}
    </button>
  )
})
Checkbox.displayName = "Checkbox"

export { Checkbox }
