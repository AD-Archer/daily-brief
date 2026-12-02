import { createTheme, type CSSVariablesResolver, type MantineColorsTuple } from "@mantine/core";

/*
 * Warm and quiet: a notebook for one person's e-ink paper.
 *   stone      #F2F0EB / #1D1B19   the desk the pages sit on
 *   leaf       #FFFFFF / #262320   the one writing surface per screen
 *   well       #F1EEE8 / #2F2B28   soft fields, no hard boxes
 *   ink        #2B2723 / #ECE7DF   text
 *   pencil     #6E665C / #A9A196   secondary text
 *   moss       #3F6E53 / #9CC2A8   actions, the current place
 *   highlighter #F3DC5C            only for "needs your eyes": AI drafts, trips to review
 *   proof red  #B03A2E            errors and destructive actions only
 */
const moss: MantineColorsTuple = [
  "#eef4f0", "#dce8e0", "#b8d0c0", "#9cc2a8", "#72a384", "#5d9572", "#4c8262", "#3f6e53", "#335a44", "#274636",
];
const highlighter: MantineColorsTuple = [
  "#fffbe3", "#fdf5cc", "#fbeb9c", "#f8e068", "#f3dc5c", "#f2d334", "#f1cf25", "#d6b616", "#bea20b", "#a48b00",
];
const proof: MantineColorsTuple = [
  "#fbedeb", "#f3d7d3", "#e6ada6", "#d98378", "#cf6155", "#c34b3e", "#b03a2e", "#9a3127", "#842920", "#6e2019",
];
// Warm greys, used for quiet icons and neutral badges.
const pencil: MantineColorsTuple = [
  "#f5f3ef", "#e9e5de", "#d4cec4", "#bdb5a9", "#a9a196", "#958c80", "#80786d", "#6e665c", "#5a534b", "#47413b",
];
// Dark surfaces share the same warm grey, so Mantine's own dark chrome matches the desk.
const dark: MantineColorsTuple = [
  "#ece7df", "#c9c2b8", "#a9a196", "#7d766d", "#4a4540", "#3a3632", "#2f2b28", "#262320", "#1d1b19", "#161412",
];

export const theme = createTheme({
  primaryColor: "moss",
  autoContrast: true,
  luminanceThreshold: 0.45,
  primaryShade: { light: 7, dark: 7 },
  colors: { moss, highlighter, proof, pencil, dark },
  fontFamily: 'Figtree, system-ui, -apple-system, "Segoe UI", sans-serif',
  fontFamilyMonospace: 'ui-monospace, "SF Mono", Menlo, monospace',
  fontSizes: { xs: "0.78rem", sm: "0.875rem", md: "0.95rem", lg: "1.05rem", xl: "1.2rem" },
  lineHeights: { xs: "1.45", sm: "1.5", md: "1.55", lg: "1.55", xl: "1.5" },
  headings: {
    fontFamily: 'Literata, "Iowan Old Style", Georgia, serif',
    fontWeight: "600",
    sizes: {
      h1: { fontSize: "1.75rem", lineHeight: "1.2" },
      h2: { fontSize: "1.375rem", lineHeight: "1.25" },
      h3: { fontSize: "1.125rem", lineHeight: "1.3" },
      h4: { fontSize: "1rem", lineHeight: "1.35" },
    },
  },
  defaultRadius: "md",
  radius: { xs: "4px", sm: "8px", md: "10px", lg: "14px", xl: "20px" },
  spacing: { xs: "8px", sm: "12px", md: "16px", lg: "24px", xl: "32px" },
  shadows: {
    xs: "0 1px 2px rgba(60, 45, 30, 0.06)",
    sm: "0 1px 2px rgba(60, 45, 30, 0.05), 0 4px 14px -6px rgba(60, 45, 30, 0.12)",
    md: "0 2px 4px rgba(60, 45, 30, 0.05), 0 12px 32px -12px rgba(60, 45, 30, 0.22)",
  },
  cursorType: "pointer",
  components: {
    Button: { defaultProps: { radius: "xl" } },
    ActionIcon: { defaultProps: { radius: "xl" } },
    Badge: { defaultProps: { radius: "xl", variant: "light", tt: "none" } },
    Chip: { defaultProps: { radius: "xl" } },
    SegmentedControl: { defaultProps: { radius: "xl" } },
    Tooltip: { defaultProps: { openDelay: 300, withArrow: true, radius: "sm" } },
    Menu: { defaultProps: { radius: "md", shadow: "md" } },
    Modal: { defaultProps: { radius: "lg", overlayProps: { backgroundOpacity: 0.3, blur: 2 } } },
    Drawer: { defaultProps: { overlayProps: { backgroundOpacity: 0.3 } } },
    Popover: { defaultProps: { radius: "md", shadow: "md" } },
    Combobox: { defaultProps: { radius: "md", shadow: "md" } },
    Notification: { defaultProps: { radius: "md" } },
    Accordion: { defaultProps: { radius: "md" } },
  },
});

/* Mantine's neutral variables, re-pointed at the notebook palette. */
export const cssVariablesResolver: CSSVariablesResolver = () => ({
  variables: {},
  light: {
    "--mantine-color-body": "#f2f0eb",
    "--mantine-color-text": "#2b2723",
    "--mantine-color-dimmed": "#6e665c",
    "--mantine-color-placeholder": "#726a60",
    "--mantine-color-default": "#f1eee8",
    "--mantine-color-default-hover": "#e9e5de",
    "--mantine-color-default-color": "#2b2723",
    "--mantine-color-default-border": "transparent",
    "--mantine-color-anchor": "#3f6e53",
  },
  dark: {
    "--mantine-color-body": "#1d1b19",
    "--mantine-color-text": "#ece7df",
    "--mantine-color-dimmed": "#a9a196",
    "--mantine-color-placeholder": "#9d958a",
    "--mantine-color-default": "#2f2b28",
    "--mantine-color-default-hover": "#3a3632",
    "--mantine-color-default-color": "#ece7df",
    "--mantine-color-default-border": "transparent",
    "--mantine-color-anchor": "#9cc2a8",
  },
});
