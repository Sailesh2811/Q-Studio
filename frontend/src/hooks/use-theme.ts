import { projectsApi } from "@/lib/api/projects";
import {
  type Theme,
  type ThemeChoice,
  applyTheme,
  followSystem,
  resolve,
  storedChoice,
} from "@/lib/theme";
import { useCallback, useEffect, useRef, useState } from "react";

/** The theme choice, synced with the signed-in user's platform setting. */
export function useTheme(signedIn: boolean) {
  const [choice, setChoice] = useState<ThemeChoice>(storedChoice);
  const [theme, setTheme] = useState<Theme>(() => resolve(storedChoice()));
  const choiceRef = useRef(choice);
  choiceRef.current = choice;

  useEffect(() => followSystem(() => choiceRef.current), []);

  // The account's choice wins over this browser's, once signed in.
  useEffect(() => {
    if (!signedIn) return;
    let live = true;
    projectsApi
      .getSetting<ThemeChoice>("theme")
      .then((v) => {
        if (live && (v === "light" || v === "dark" || v === "system")) {
          setChoice(v);
          setTheme(applyTheme(v));
        }
      })
      .catch(() => {
        // Offline: this browser's choice stays.
      });
    return () => {
      live = false;
    };
  }, [signedIn]);

  const choose = useCallback(
    (next: ThemeChoice) => {
      setChoice(next);
      setTheme(applyTheme(next));
      if (signedIn) void projectsApi.putSetting("theme", next).catch(() => {});
    },
    [signedIn],
  );

  return { choice, theme, choose };
}
