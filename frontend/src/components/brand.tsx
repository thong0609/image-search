import Link from "next/link";
import { cn } from "@/lib/utils";

/** Wordmark với nét vàng thếp: dấu nhận diện của giao diện. */
export function Brand({
  large = false,
  className,
}: {
  large?: boolean;
  className?: string;
}) {
  return (
    <Link
      href="/"
      className={cn(
        "inline-block shrink-0 font-display font-semibold tracking-tight",
        large ? "text-6xl sm:text-8xl" : "text-2xl",
        className,
      )}
    >
      tìm ảnh
      <span
        aria-hidden
        className={cn(
          "block rounded-full bg-gold",
          large ? "mt-2 h-1.5 w-2/5" : "mt-0.5 h-0.5 w-1/2",
        )}
      />
    </Link>
  );
}
