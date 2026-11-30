import { Button } from "./button";

export function Pagination({
  summary,
  previousLabel = "Trước",
  nextLabel = "Sau",
  hasPrevious,
  hasNext,
  onPrevious,
  onNext,
}: {
  summary?: string;
  previousLabel?: string;
  nextLabel?: string;
  hasPrevious: boolean;
  hasNext: boolean;
  onPrevious: () => void;
  onNext: () => void;
}) {
  return (
    <div className="flex items-center justify-end gap-2 border-t border-input/70 px-5 py-3 text-sm">
      {summary && (
        <span className="mr-auto text-muted-foreground tabular-nums">
          {summary}
        </span>
      )}
      <Button
        type="button"
        variant="outline"
        size="sm"
        disabled={!hasPrevious}
        onClick={onPrevious}
      >
        {previousLabel}
      </Button>
      <Button
        type="button"
        variant="outline"
        size="sm"
        disabled={!hasNext}
        onClick={onNext}
      >
        {nextLabel}
      </Button>
    </div>
  );
}
