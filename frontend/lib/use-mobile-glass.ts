"use client";
import { useEffect, useState } from "react";

export type MobileGlassConfig = {
  isCoarse: boolean;
  isMobile: boolean;
  pull: boolean;
  tempo: "default" | "quick";
};

/**
 * Detects coarse touch pointers and mobile viewports so liquid-glass surfaces
 * disable gel-drag (`pull: false`) to avoid hijacking touch scroll and use
 * snappier `quick` transitions on mobile devices.
 */
export function useMobileGlass(): MobileGlassConfig {
  const [state, setState] = useState<{ isCoarse: boolean; isMobile: boolean }>({
    isCoarse: false,
    isMobile: false,
  });

  useEffect(() => {
    const coarseMedia = window.matchMedia("(pointer: coarse)");
    const mobileMedia = window.matchMedia("(max-width: 767px)");
    const sync = () =>
      setState({
        isCoarse: coarseMedia.matches,
        isMobile: mobileMedia.matches,
      });
    sync();
    coarseMedia.addEventListener("change", sync);
    mobileMedia.addEventListener("change", sync);
    return () => {
      coarseMedia.removeEventListener("change", sync);
      mobileMedia.removeEventListener("change", sync);
    };
  }, []);

  return {
    isCoarse: state.isCoarse,
    isMobile: state.isMobile,
    pull: !state.isCoarse,
    tempo: state.isCoarse ? "quick" : "default",
  };
}
