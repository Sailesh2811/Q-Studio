import { type ClassValue, clsx } from "clsx";
import { extendTailwindMerge } from "tailwind-merge";

/**
 * tailwind-merge has no way to know about our semantic font-size scale, so it
 * classifies `text-body-sm` and friends as colours — which means a later
 * `text-foreground` in the same cn() call silently drops the size. Registering
 * the scale keeps size and colour in separate conflict groups.
 */
const twMerge = extendTailwindMerge({
  extend: {
    classGroups: {
      "font-size": [
        {
          text: [
            "xxs",
            "mmd",
            "display",
            "heading-1",
            "heading-2",
            "heading-3",
            "title",
            "body",
            "body-sm",
            "caption",
          ],
        },
      ],
    },
  },
});

export function cn(...inputs: ClassValue[]) {
  return twMerge(clsx(inputs));
}
