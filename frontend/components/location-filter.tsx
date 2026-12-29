"use client";
import { useEffect, useId, useRef, useState } from "react";
import { api } from "@/lib/api";
import { GlassLayer } from "./liquid-glass";
import { GlassInput } from "./liquid-glass/glass-input";

type LocationOption = { location: string; count: number };

export function LocationFilter() {
  const id = useId();
  const root = useRef<HTMLDivElement>(null);
  const input = useRef<HTMLInputElement>(null);
  const [text, setText] = useState("");
  const [selected, setSelected] = useState<string | null>(null);
  const [suggestions, setSuggestions] = useState<LocationOption[]>([]);
  const [open, setOpen] = useState(false);
  const [active, setActive] = useState(-1);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [total, setTotal] = useState(0);

  useEffect(() => {
    if (selected !== null) input.current?.form?.requestSubmit();
  }, [selected]);

  useEffect(() => {
    if (!open) return;
    let current = true;
    setLoading(true);
    setError("");
    const timer = setTimeout(() => {
      api<{ locations: LocationOption[]; total: number }>(
        `/jobs/locations?q=${encodeURIComponent(text)}&limit=20`,
      )
        .then((data) => {
          if (current) {
            setSuggestions(data.locations);
            setTotal(data.total);
            setActive(-1);
          }
        })
        .catch((err) => {
          if (current) setError(err.message);
        })
        .finally(() => {
          if (current) setLoading(false);
        });
    }, 180);
    return () => {
      current = false;
      clearTimeout(timer);
    };
  }, [text, open]);

  useEffect(() => {
    if (!open) return;
    const onPointerDown = (event: PointerEvent) => {
      if (root.current && !root.current.contains(event.target as Node)) {
        setOpen(false);
        setActive(-1);
      }
    };
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        setOpen(false);
        setActive(-1);
      }
    };
    const form = input.current?.form;
    const onSubmit = () => {
      setOpen(false);
      setActive(-1);
    };
    document.addEventListener("pointerdown", onPointerDown, true);
    document.addEventListener("keydown", onKeyDown, true);
    form?.addEventListener("submit", onSubmit);
    return () => {
      document.removeEventListener("pointerdown", onPointerDown, true);
      document.removeEventListener("keydown", onKeyDown, true);
      form?.removeEventListener("submit", onSubmit);
    };
  }, [open]);

  function choose(loc: string) {
    setText(loc);
    setSelected(loc);
    setOpen(false);
    setActive(-1);
  }

  return (
    <div
      ref={root}
      className="company-filter"
      onBlur={(event) => {
        if (!event.currentTarget.contains(event.relatedTarget)) setOpen(false);
      }}
    >
      <label htmlFor={id}>Location</label>
      <GlassInput
        ref={input}
        id={id}
        size="lg"
        className="!w-full"
        clearable
        role="combobox"
        aria-autocomplete="list"
        aria-expanded={open}
        aria-controls={`${id}-options`}
        aria-activedescendant={open && active >= 0 ? `${id}-option-${active}` : undefined}
        autoComplete="off"
        placeholder="City or country"
        value={text}
        onFocus={() => setOpen(true)}
        onValueChange={(val) => {
          setText(val);
          setSelected(null);
          setOpen(val.length > 0 || document.activeElement === input.current);
          setActive(-1);
        }}
        onKeyDown={(event) => {
          if (event.key === "Escape") {
            setOpen(false);
            setActive(-1);
          }
          if (event.key === "ArrowDown" || event.key === "ArrowUp") {
            event.preventDefault();
            setOpen(true);
            setActive((index) =>
              !suggestions.length
                ? -1
                : index < 0
                ? event.key === "ArrowDown"
                  ? 0
                  : suggestions.length - 1
                : (index + (event.key === "ArrowDown" ? 1 : -1) + suggestions.length) %
                  suggestions.length,
            );
          }
          if (event.key === "Enter" && open && active >= 0 && suggestions[active]) {
            event.preventDefault();
            choose(suggestions[active].location);
          }
        }}
      />
      <input type="hidden" name="location" value={text.trim()} />
      {open && (
        <div data-glass-host="" className="company-suggestions">
          <GlassLayer material="clear" tint={0.65} blur={10} />
          {!loading && !error && total > suggestions.length && (
            <p className="small muted" role="status">
              Showing {suggestions.length} of {total.toLocaleString()} locations. Type to narrow.
            </p>
          )}
          <ul id={`${id}-options`} role="listbox" aria-label="Location suggestions">
            {suggestions.map((item, index) => (
              <li
                key={item.location}
                id={`${id}-option-${index}`}
                role="option"
                aria-selected={index === active}
                onMouseDown={(event) => event.preventDefault()}
                onMouseEnter={() => setActive(index)}
                onClick={() => choose(item.location)}
              >
                <span>{item.location}</span>
                <small className="muted">{item.count.toLocaleString()} roles</small>
              </li>
            ))}
          </ul>
          {(loading || error || !suggestions.length) && (
            <p className="small muted" role="status">
              {loading ? "Searching locations…" : error || "No matching locations found."}
            </p>
          )}
        </div>
      )}
    </div>
  );
}
