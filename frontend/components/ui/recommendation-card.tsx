"use client";

import { useEffect, useState } from "react";
import type { Field } from "@/lib/types";

export type RecommendationCardProps = {
  value: Field["value"];
  confidence?: number | null;
  winnerProbability?: number | null;
  uncertain?: boolean;
  confirmed: boolean;
  disabled?: boolean;
  onConfirm: () => void;
  onClear: () => void;
  onUndo: (previousValue: Field["value"]) => void;
};

export function RecommendationCard({
  value,
  confidence,
  winnerProbability,
  uncertain = false,
  confirmed,
  disabled = false,
  onConfirm,
  onClear,
  onUndo,
}: RecommendationCardProps) {
  const [undoValue, setUndoValue] = useState<Field["value"] | undefined>(undefined);

  const hasValue =
    value !== null &&
    value !== "" &&
    (!Array.isArray(value) || value.length > 0) &&
    value !== false;

  useEffect(() => {
    if (hasValue && undoValue !== undefined) {
      setUndoValue(undefined);
    }
  }, [hasValue, undoValue]);

  const confidencePct =
    confidence != null ? Math.round(Math.max(0, Math.min(1, confidence)) * 100) : null;
  const winnerPct =
    winnerProbability != null
      ? Math.round(Math.max(0, Math.min(1, winnerProbability)) * 100)
      : null;

  return (
    <div
      className={`recommendation-card${uncertain ? " is-uncertain" : ""}${
        confirmed ? " is-confirmed" : ""
      }`}
    >
      <div className="recommendation-card-top">
        <div className="recommendation-card-heading">
          <span className="recommendation-badge">
            {uncertain ? "Uncertain AI mapping" : "AI profile mapping"}
          </span>
          {confidencePct !== null ? (
            <span className="recommendation-score">
              {confidencePct}%
              {winnerPct !== null ? (
                <span className="recommendation-subscore"> · winner {winnerPct}%</span>
              ) : null}
            </span>
          ) : null}
        </div>
        <div className="recommendation-actions">
          <button
            type="button"
            className="button secondary small recommendation-btn"
            disabled={disabled || confirmed || !hasValue}
            onClick={onConfirm}
          >
            {confirmed ? "Confirmed" : "Confirm"}
          </button>
          {hasValue ? (
            <button
              type="button"
              className="text-button small recommendation-btn-text"
              disabled={disabled}
              onClick={() => {
                setUndoValue(value);
                onClear();
              }}
            >
              Clear
            </button>
          ) : undoValue !== undefined ? (
            <button
              type="button"
              className="text-button small recommendation-btn-text"
              disabled={disabled}
              onClick={() => {
                const previous = undoValue;
                setUndoValue(undefined);
                onUndo(previous);
              }}
            >
              Undo
            </button>
          ) : null}
        </div>
      </div>

      {confidencePct !== null ? (
        <div
          className="recommendation-meter"
          role="meter"
          aria-label="Decision confidence"
          aria-valuenow={confidencePct}
          aria-valuemin={0}
          aria-valuemax={100}
        >
          <div
            className={`recommendation-meter-fill${uncertain ? " is-uncertain" : ""}`}
            style={{ width: `${confidencePct}%` }}
          />
        </div>
      ) : (
        <p className="small muted recommendation-unavailable">
          Confidence/probability scores are unavailable; verify this mapping before confirming.
        </p>
      )}

      {uncertain ? (
        <p className="small recommendation-warning">
          Uncertain mapping — check this value carefully before confirming.
        </p>
      ) : null}

      <p className="small muted recommendation-disclaimer">
        Decision confidence — not measured accuracy.
      </p>
    </div>
  );
}
