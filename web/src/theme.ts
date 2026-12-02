import { createTheme, type CSSVariablesResolver, type MantineColorsTuple } from "@mantine/core";

/*
 * Paper and ink: the editor matches the newspaper it makes.
 *   desk       #FAFAF7 / #141414   the background the pages sit on
 *   leaf       #FFFFFF / #1E1E1E   the one writing surface per screen, with a hairline edge
 *   ink        #161616 / #ECECEC   text
 *   pencil     #5E5E5A / #A3A3A3   secondary text
 *   slate      #3B5B7A / #9FB7CF   actions, links, the current place
 *   highlighter #F3DC5C            only for "needs your eyes": AI drafts, trips to review
 *   proof red  #B03A2E            errors and destructive actions only
 */
const slate: MantineColorsTuple = [
  "#eef2f6", "#dbe3ec", "#b9c9d9", "#9fb7cf", "#7d9bb9", "#6a8aab", "#55779a", "#3b5b7a", "#2f4a64", "#243a4f",
];
const highlighter: MantineColorsTuple = [
  "#fffbe3", "#fdf5cc", "#fbeb9c", "#f8e068", "#f3dc5c", "#f2d334", "#f1cf25", "#d6b616", "#bea20b", "#a48b00",
];
const proof: MantineColorsTuple = [
  "#fbedeb", "#f3d7d3", "#e6ada6", "#d98378", "#cf6155", "#c34b3e", "#b03a2e", "#9a3127", "#842920", "#6e2019",
];
// Neutral greys, used for quiet icons and neutral badges.
const pencil: MantineColorsTuple = [
  "#f5f5f4", "#e9e9e7", "#d4d4d1", "#bcbcb8", "#a3a3a0", "#8c8c88", "#767672", "#5e5e5a", "#4b4b48", "#383836",
];
// Dark surfaces: true neutral greys, no brown tint.
const dark: MantineColorsTuple = [
  "#ececec", "#c8c8c8", "#a3a3a3", "#767676", "#4a4a4a", "#3a3a3a", "#2c2c2c", "#1e1e1e", "#141414", "#0e0e0e",
];

export const theme = createTheme({
  primaryColor: "slate",
  autoContrast: true,
  luminanceThreshold: 0.45,
  primaryShade: { light: 7, dark: 7 },
  colors: { slate, highlighter, proof, pencil, dark },
  fontFamily: 'Figtree, system-ui, -apple-system, "Segoe UI", sans-serif',
  fontFamilyMonospace: 'ui-monospace, "SF Mono", Menlo, monospace',
  fontSizes: { xs: "0.78rem", sm: "0.875rem", md: "0.95rem", lg: "1.05rem", xl: "1.2rem" },
  lineHeights: { xs: "1.45", sm: "1.5", md: "1.55", lg: "1.55", xl: "1.5" },
  headings: {
    fontFamily: 'Literata, "Iowan Old Style", Georgia, serif',
    fontWeight: "600",
    sizes: {
      h1: { fontSize: "1.5rem", lineHeight: "1.25" },
      h2: { fontSize: "1.25rem", lineHeight: "1.3" },
      h3: { fontSize: "1.0625rem", lineHeight: "1.35" },
      h4: { fontSize: "1rem", lineHeight: "1.35" },
    },
  },
  /* Small radii only: 2 (tags), 4 (controls), 6 (overlays). Nothing in the app is a pill. */
  defaultRadius: "sm",
  radius: { xs: "2px", sm: "4px", md: "6px", lg: "6px", xl: "6px" },
  spacing: { xs: "8px", sm: "12px", md: "16px", lg: "24px", xl: "32px" },
  shadows: {
    xs: "0 1px 2px rgba(0, 0, 0, 0.06)",
    sm: "0 1px 2px rgba(0, 0, 0, 0.06), 0 4px 12px -4px rgba(0, 0, 0, 0.10)",
    md: "0 2px 4px rgba(0, 0, 0, 0.06), 0 12px 28px -10px rgba(0, 0, 0, 0.20)",
  },
  cursorType: "pointer",
  components: {
    Badge: { defaultProps: { radius: "xs", variant: "light", tt: "none" } },
    Tooltip: { defaultProps: { openDelay: 300, withArrow: true, radius: "sm" } },
    Menu: { defaultProps: { radius: "md", shadow: "md" } },
    Modal: { defaultProps: { radius: "md", overlayProps: { backgroundOpacity: 0.35 } } },
    Drawer: { defaultProps: { overlayProps: { backgroundOpacity: 0.35 } } },
    Popover: { defaultProps: { radius: "md", shadow: "md" } },
    Combobox: { defaultProps: { radius: "md", shadow: "md" } },
    Notification: { defaultProps: { radius: "md" } },
    Accordion: { defaultProps: { radius: "sm" } },
    Switch: { defaultProps: { radius: "xs" } },
    Pill: { defaultProps: { radius: "xs" } },
    Chip: { defaultProps: { radius: "sm" } },
  },
});

/* Mantine's neutral variables, re-pointed at the paper-and-ink palette. */
export const cssVariablesResolver: CSSVariablesResolver = () => ({
  variables: {},
  light: {
    "--mantine-color-body": "#fafaf7",
    "--mantine-color-text": "#161616",
    "--mantine-color-dimmed": "#5e5e5a",
    "--mantine-color-placeholder": "#6e6e6a",
    "--mantine-color-default": "#ffffff",
    "--mantine-color-default-hover": "#f4f4f1",
    "--mantine-color-default-color": "#161616",
    "--mantine-color-default-border": "var(--edge)",
    "--mantine-color-anchor": "#3b5b7a",
  },
  dark: {
    "--mantine-color-body": "#141414",
    "--mantine-color-text": "#ececec",
    "--mantine-color-dimmed": "#a3a3a3",
    "--mantine-color-placeholder": "#8e8e8e",
    "--mantine-color-default": "#262626",
    "--mantine-color-default-hover": "#303030",
    "--mantine-color-default-color": "#ececec",
    "--mantine-color-default-border": "var(--edge)",
    "--mantine-color-anchor": "#9fb7cf",
  },
});
