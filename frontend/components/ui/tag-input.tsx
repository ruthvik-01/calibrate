"use client";

import { useRef, useState, type ClipboardEvent, type KeyboardEvent } from "react";

export type TagInputProps = {
  id?: string;
  values: string[];
  onChange: (next: string[]) => void;
  placeholder?: string;
  ariaLabel?: string;
  disabled?: boolean;
};

export function TagInput({
  id,
  values,
  onChange,
  placeholder,
  ariaLabel,
  disabled = false,
}: TagInputProps) {
  const [draft, setDraft] = useState("");
  const inputRef = useRef<HTMLInputElement>(null);

  function addTokens(raw: string) {
    const tokens = raw
      .split(/[,\n]+/)
      .map((item) => item.trim())
      .filter(Boolean);
    if (!tokens.length) return;

    const seen = new Set(values.map((item) => item.toLowerCase()));
    const added: string[] = [];
    for (const token of tokens) {
      const key = token.toLowerCase();
      if (!seen.has(key)) {
        seen.add(key);
        added.push(token);
      }
    }
    if (added.length > 0) {
      onChange([...values, ...added]);
    }
  }

  function handleKeyDown(event: KeyboardEvent<HTMLInputElement>) {
    if (disabled) return;
    if (event.key === "Enter" || event.key === ",") {
      event.preventDefault();
      if (draft.trim()) {
        addTokens(draft);
        setDraft("");
      }
      return;
    }
    if (event.key === "Backspace" && draft === "" && values.length > 0) {
      event.preventDefault();
      onChange(values.slice(0, -1));
    }
  }

  function handlePaste(event: ClipboardEvent<HTMLInputElement>) {
    if (disabled) return;
    const text = event.clipboardData.getData("text");
    if (/[,\n]/.test(text)) {
      event.preventDefault();
      addTokens(`${draft}${text}`);
      setDraft("");
    }
  }

  function handleBlur() {
    if (disabled) return;
    if (draft.trim()) {
      addTokens(draft);
      setDraft("");
    }
  }

  return (
    <div
      className={`tag-input${disabled ? " is-disabled" : ""}`}
      onClick={() => {
        if (!disabled) inputRef.current?.focus();
      }}
    >
      {values.map((tag, index) => (
        <span key={`${tag.toLowerCase()}-${index}`} className="tag-chip">
          <span className="tag-chip-text">{tag}</span>
          <button
            type="button"
            className="tag-chip-remove"
            aria-label={`Remove ${tag}`}
            disabled={disabled}
            onClick={(event) => {
              event.stopPropagation();
              onChange(values.filter((_, idx) => idx !== index));
            }}
          >
            ×
          </button>
        </span>
      ))}
      <input
        ref={inputRef}
        id={id}
        type="text"
        className="tag-input-field"
        value={draft}
        disabled={disabled}
        placeholder={values.length === 0 ? placeholder : ""}
        aria-label={ariaLabel}
        onChange={(event) => setDraft(event.target.value)}
        onKeyDown={handleKeyDown}
        onPaste={handlePaste}
        onBlur={handleBlur}
      />
    </div>
  );
}
