"use client";

import { useRef, useState, type FormEvent } from "react";
import { Search, X } from "lucide-react";

type Props = {
  initial: string;
  onSearch: (query: string) => void;
  autoFocus?: boolean;
  large?: boolean;
};

export function SearchBox({ initial, onSearch, autoFocus, large }: Props) {
  const [text, setText] = useState(initial);
  const input = useRef<HTMLInputElement>(null);

  function submit(event: FormEvent) {
    event.preventDefault();
    const query = text.trim();
    if (!query) return;
    input.current?.blur();
    onSearch(query);
  }

  return (
    <form
      role="search"
      onSubmit={submit}
      className={`flex w-full items-center rounded-[10px] border-2 bg-surface pr-2 transition-colors focus-within:border-foreground hover:border-foreground/60 ${large ? "h-16 border-foreground/80 pl-5 text-lg" : "h-12 border-input pl-4"}`}
    >
      <input
        ref={input}
        type="text"
        value={text}
        onChange={(event) => setText(event.target.value)}
        maxLength={500}
        autoFocus={autoFocus}
        enterKeyHint="search"
        aria-label="Bạn muốn tìm ảnh gì?"
        placeholder="Bạn muốn tìm ảnh gì?"
        className="min-w-0 flex-1 bg-transparent outline-none placeholder:text-muted-foreground focus-visible:outline-none"
      />
      {text && (
        <button
          type="button"
          aria-label="Xóa câu tìm kiếm"
          onClick={() => {
            setText("");
            input.current?.focus();
          }}
          className="grid size-9 cursor-pointer place-items-center rounded-lg text-muted-foreground hover:bg-muted"
        >
          <X size={18} />
        </button>
      )}
      <button
        type="submit"
        aria-label="Tìm kiếm"
        className="grid size-10 cursor-pointer place-items-center rounded-lg bg-primary text-primary-foreground hover:bg-primary/90"
      >
        <Search size={20} />
      </button>
    </form>
  );
}
