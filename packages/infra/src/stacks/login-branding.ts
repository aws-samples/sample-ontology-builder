/**
 * The hosted sign-in's look (Cognito Managed Login): Knoria's own palette, from the web's
 * tokens (packages/web/src/styles/tokens.css), dark as the app is. Eight-digit RGBA. No
 * logo: an enabled logo slot with no asset uploaded renders as a black box, and the
 * page's name is the app's own landing's to say. The light-mode values are the dark ones:
 * the page is fixed to dark (colorSchemeMode) and the app has no light theme to match.
 *
 * The primary button is light with dark words, as Managed Login's own dark mode draws it:
 * white words asked for on the app's slate-teal came out dark on it (2.8:1), so the
 * button does not lean on its text colour being taken. Its words read at WCAG AA or more
 * in every state on either text colour, ours or the page's own default (BUTTON_TEXT
 * below); the stack tests measure each.
 */

const TOKENS = {
  bg: '0b1216ff',
  surface: '182329ff',
  soft: '233139ff',
  line: '35464eff',
  ink: 'e8f0f2ff',
  muted: 'b7c5cbff',
  primary: '375c69ff',
  brand: '9dc9d4ff',
  link: 'bddfe7ff',
  brandSoft: '203740ff',
  hover: '2b414bff',
  accent: '6d929eff',
  onPrimary: 'ffffffff',
} as const;

/**
 * The primary button: the brand's light teal, lighter on hover, deeper pressed, the
 * accent while it waits (disabled), its words in the app's own background colour.
 * Managed Login's schema may give the disabled state no text colour (AWS's own example has
 * only its background and border, and Cognito drops what its schema lacks), so that state
 * too is measured on both text colours.
 */
export const PRIMARY_BUTTON = {
  defaults: { backgroundColor: TOKENS.brand, textColor: TOKENS.bg },
  hover: { backgroundColor: TOKENS.link, textColor: TOKENS.bg },
  active: { backgroundColor: '86b9c6ff', textColor: TOKENS.bg },
  disabled: { backgroundColor: TOKENS.accent, borderColor: TOKENS.accent, textColor: TOKENS.bg },
} as const;

/** The words a primary button may be drawn in: ours, and Managed Login's dark-mode default. */
export const BUTTON_TEXT = [TOKENS.bg, '000716ff'] as const;

const both = <T>(mode: T) => ({ lightMode: mode, darkMode: mode });

export const loginBrandingSettings = {
  components: {
    form: {
      borderRadius: 16,
      logo: { location: 'CENTER', position: 'TOP', enabled: false, formInclusion: 'IN' },
      ...both({ backgroundColor: TOKENS.surface, borderColor: TOKENS.line }),
    },
    pageBackground: {
      image: { enabled: false },
      ...both({ color: TOKENS.bg }),
    },
    primaryButton: both(PRIMARY_BUTTON),
    secondaryButton: both({
      defaults: {
        backgroundColor: TOKENS.surface,
        borderColor: TOKENS.line,
        textColor: TOKENS.muted,
      },
      hover: {
        backgroundColor: TOKENS.brandSoft,
        borderColor: TOKENS.brand,
        textColor: TOKENS.link,
      },
      active: { backgroundColor: TOKENS.hover, borderColor: TOKENS.accent, textColor: TOKENS.ink },
    }),
    pageText: both({
      headingColor: TOKENS.ink,
      bodyColor: TOKENS.muted,
      descriptionColor: TOKENS.muted,
    }),
  },
  componentClasses: {
    input: {
      borderRadius: 10,
      ...both({
        defaults: { backgroundColor: TOKENS.soft, borderColor: TOKENS.line },
        placeholderColor: TOKENS.muted,
      }),
    },
    inputLabel: both({ textColor: TOKENS.muted }),
    link: both({ defaults: { textColor: TOKENS.link }, hover: { textColor: TOKENS.ink } }),
    focusState: both({ borderColor: TOKENS.brand }),
    optionControls: both({
      defaults: { backgroundColor: TOKENS.surface, borderColor: TOKENS.line },
      selected: { backgroundColor: TOKENS.primary, foregroundColor: TOKENS.onPrimary },
    }),
  },
  categories: {
    form: {
      displayGraphics: true,
      instructions: { enabled: false },
      // The app sends its own language (`lang`), so the page follows the app's choice.
      languageSelector: { enabled: false },
      location: { horizontal: 'CENTER', vertical: 'CENTER' },
    },
    global: {
      colorSchemeMode: 'DARK',
      pageHeader: { enabled: false },
      pageFooter: { enabled: false },
      spacingDensity: 'REGULAR',
    },
    auth: {
      authMethodOrder: [[{ display: 'INPUT', type: 'USERNAME_PASSWORD' }]],
    },
  },
};
