import { createContext, useContext, type ReactNode } from "react";
import { Badge, Group, PasswordInput, TextInput, Tooltip } from "@mantine/core";
import type { EnvInfo } from "../api";

/** Access to .env values and pending .env edits for fields that reference ${VAR}. */
export type EnvCtx = {
  env: Record<string, EnvInfo>;
  envDraft: Record<string, string>;
  setEnv: (name: string, value: string) => void;
};
export const EnvContext = createContext<EnvCtx>({ env: {}, envDraft: {}, setEnv: () => {} });

const REF = /\$\{([A-Za-z0-9_]+)(?::-([^}]*))?\}/;
const SECRETISH = /KEY|TOKEN|PASSWORD|SECRET/i;

/**
 * A config value. If it references ${VAR}, the input edits that variable in .env instead
 * (masked when it looks like a secret), keeping surrounding text such as "Bearer " fixed.
 */
export function EnvField(props: {
  label: ReactNode;
  value: unknown;
  onChange: (v: string) => void;
  placeholder?: string;
  description?: ReactNode;
  mono?: boolean;
}) {
  const ctx = useContext(EnvContext);
  const str = props.value === undefined || props.value === null ? "" : String(props.value);
  const m = str.match(REF);
  const ff = props.mono ? { input: { fontFamily: "var(--mantine-font-family-monospace)", fontSize: 13 } } : undefined;

  if (m && m.index !== undefined) {
    const name = m[1];
    const info = ctx.env[name];
    const secret = info?.secret ?? SECRETISH.test(name);
    const prefix = str.slice(0, m.index).trim();
    const current = ctx.envDraft[name] ?? (secret ? "" : info?.value ?? "");
    const placeholder = secret
      ? info?.set ? `Saved (${info.hint || "hidden"}). Type to replace.` : "Not set"
      : m[2] ? `Default: ${m[2]}` : "Not set";
    const label = (
      <Group gap={6} wrap="nowrap" component="span">
        <span>{props.label}</span>
        <Tooltip label={`Stored in .env as ${name}, never in config or history`}>
          <Badge size="xs" color="graphite" variant="outline" tt="none">.env {name}</Badge>
        </Tooltip>
      </Group>
    );
    const common = {
      label, value: current, placeholder, description: props.description, styles: ff,
      leftSection: prefix ? <span style={{ fontSize: 12, color: "var(--graphite)" }}>{prefix}</span> : undefined,
      leftSectionWidth: prefix ? prefix.length * 8 + 16 : undefined,
      autoComplete: "off",
      onChange: (e: React.ChangeEvent<HTMLInputElement>) => ctx.setEnv(name, e.currentTarget.value),
    };
    return secret ? <PasswordInput {...common} /> : <TextInput {...common} />;
  }

  return (
    <TextInput
      label={props.label}
      value={str}
      placeholder={props.placeholder}
      description={props.description}
      styles={ff}
      spellCheck={false}
      onChange={(e) => props.onChange(e.currentTarget.value)}
    />
  );
}
