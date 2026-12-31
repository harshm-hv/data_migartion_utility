import { Button } from "./AppShell";

export function ValidationActions({ pending, ready, validated, onBack, onValidate }: {
  pending: boolean; ready: boolean; validated: boolean; onBack: () => void; onValidate: () => void;
}) {
  return <div className="step-actions validate-actions">
    <Button variant="secondary" onClick={onBack}>← Back</Button>
    <Button disabled={pending || !ready} tip="Check mapped rows for errors and warnings without writing to Odoo." onClick={onValidate}>
      {pending ? "Checking data…" : validated ? "Run validation again" : "Run validation →"}
    </Button>
  </div>;
}

export function ValidationFooter({ contacts, hasErrors, disabled, onContinue }: {
  contacts: boolean; hasErrors: boolean; disabled: boolean; onContinue: () => void;
}) {
  return <div className="validation-next">
    <span>{contacts || hasErrors ? "You can still continue. Dry run will show which rows can be imported." : "Validation looks clean. Continue to a read-only dry run."}</span>
    <Button disabled={disabled} onClick={onContinue}>Continue to dry run →</Button>
  </div>;
}
