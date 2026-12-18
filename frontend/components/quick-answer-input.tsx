"use client";
import { useState } from "react";
import { quickAnswerOptions } from "@/lib/bulk";
import type { Field } from "@/lib/types";
import { Select } from "./select";

const CUSTOM_VALUE = "__custom__";

export function QuickAnswerInput({
  field,
  value,
  disabled = false,
  describedBy,
  onChange,
}: {
  field: Field;
  value: string;
  disabled?: boolean;
  describedBy?: string;
  onChange: (value: string) => void;
}) {
  const presets = quickAnswerOptions(field);
  const matchesPreset = !!presets?.some((opt) => opt.value === value);
  const [customMode, setCustomMode] = useState(() => !!value && !matchesPreset);

  if (!presets) {
    return (
      <input
        name={`field-${field.field_key}`}
        aria-describedby={describedBy}
        disabled={disabled}
        type={["email", "tel", "url", "number", "date"].includes(field.input_type) ? field.input_type : "text"}
        maxLength={10000}
        value={value}
        onChange={(e) => onChange(e.target.value)}
      />
    );
  }

  const showingCustom = customMode || (!!value && !matchesPreset);
  const selectValue = showingCustom ? CUSTOM_VALUE : value;

  return (
    <>
      <Select
        describedBy={describedBy}
        disabled={disabled}
        value={selectValue}
        onChange={(next) => {
          if (next === CUSTOM_VALUE) {
            setCustomMode(true);
            if (matchesPreset) onChange("");
          } else {
            setCustomMode(false);
            onChange(next);
          }
        }}
        options={[...presets, { value: CUSTOM_VALUE, label: "Other (type custom answer)" }]}
      />
      {showingCustom && (
        <input
          name={`field-${field.field_key}-custom`}
          aria-describedby={describedBy}
          disabled={disabled}
          type="text"
          maxLength={10000}
          placeholder="Type your answer…"
          style={{ marginTop: 8 }}
          value={value}
          onChange={(e) => onChange(e.target.value)}
        />
      )}
    </>
  );
}
