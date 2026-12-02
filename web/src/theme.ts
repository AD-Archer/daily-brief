import { createTheme, type MantineColorsTuple } from "@mantine/core";

/*
 * A proofreading room for one person's e-ink paper.
 *   paper      #F6F7F9  cool proof paper (the page behind everything)
 *   ink        #1B2140  type, primary actions
 *   graphite   #5A6173  secondary text
 *   rule       #DCE0E7  hairlines and input borders
 *   proof red  #B8322A  errors and destructive actions only
 *   highlighter #F3DC5C "this needs your eyes": AI drafts, trips to review
 */
const ink: MantineColorsTuple = [
  "#eef0f6", "#dde1ec", "#b9c0d8", "#929dc3", "#7280b2", "#5d6da8", "#5263a4", "#43528f", "#3a4880", "#1b2140",
];
const highlighter: MantineColorsTuple = [
  "#fffbe3", "#fdf5cc", "#fbeb9c", "#f8e068", "#f3dc5c", "#f2d334", "#f1cf25", "#d6b616", "#bea20b", "#a48b00",
];
const proof: MantineColorsTuple = [
  "#fdeceb", "#f6d6d3", "#ecaaa5", "#e27c74", "#d9564c", "#d43e33", "#b8322a", "#a52b23", "#93251f", "#801c16",
];
const graphite: MantineColorsTuple = [
  "#f3f4f6", "#e5e7eb", "#cbcfd8", "#aeb3c1", "#959bad", "#868ca0", "#7d849a", "#6b7287", "#5a6173", "#4a5063",
];

// Dark surfaces tinted with the same ink, so inputs and panels match the page.
const dark: MantineColorsTuple = [
  "#e6e8f1", "#c3c7d7", "#9ba1b8", "#717894", "#4d536f", "#363c58", "#282d47", "#1d2139", "#161a2e", "#101324",
];

export const theme = createTheme({
  primaryColor: "ink",
  autoContrast: true,
  luminanceThreshold: 0.4,
  primaryShade: { light: 9, dark: 2 },
  colors: { ink, highlighter, proof, graphite, dark },
  fontFamily: '"Instrument Sans", system-ui, -apple-system, sans-serif',
  fontFamilyMonospace: 'ui-monospace, "SF Mono", Menlo, monospace',
  headings: {
    fontFamily: 'Literata, "Iowan Old Style", Georgia, serif',
    fontWeight: "600",
    sizes: {
      h1: { fontSize: "2rem", lineHeight: "1.15" },
      h2: { fontSize: "1.5rem", lineHeight: "1.2" },
      h3: { fontSize: "1.2rem", lineHeight: "1.3" },
      h4: { fontSize: "1rem", lineHeight: "1.35" },
    },
  },
  defaultRadius: "sm",
  radius: { xs: "2px", sm: "4px", md: "6px", lg: "10px", xl: "16px" },
  cursorType: "pointer",
  components: {
    Button: { defaultProps: { radius: "sm" } },
    Badge: { defaultProps: { radius: "sm", variant: "light" } },
    Tooltip: { defaultProps: { openDelay: 300, withArrow: true } },
  },
});
