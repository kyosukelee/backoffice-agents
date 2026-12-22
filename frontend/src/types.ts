// backend/src/backoffice/schemas.py と aws/api.py が返す形
export type Severity = '高' | '中' | '低';
export type Decision = 'post' | 'hold' | 'skip';
export type RunState = 'planning' | 'reviewing' | 'waiting' | 'executing' | 'done' | 'stopped' | 'rejected' | 'failed';

export interface BankAccount { bank: string; branch: string; account_type: string; number: string; holder: string }
export interface Line { item: string; qty: number; unit: string; unit_price: number; amount: number; tax_rate: number }
export interface Flag { type: string; severity: Severity; message: string; detail: Record<string, unknown> }
export interface JournalLine { side: 'debit' | 'credit'; account: string; amount: number; tax_category?: string | null; note?: string | null }
export interface JournalPayload { date: string; description: string; lines: JournalLine[] }
export interface PaymentPayload { date: string; amount: number; vendor: string; note?: string | null; account?: BankAccount }
export type Action =
  | { type: 'post_journal'; payload: JournalPayload }
  | { type: 'schedule_payment'; payload: PaymentPayload }
  | { type: 'draft_email'; payload: { to: string; body: string } }
  | { type: 'record_duplicate'; payload: { invoice_no: string; duplicate_of: string } };

export interface PlanItem {
  invoice_key: string;
  file: string;
  vendor_id: string | null;
  decision: Decision;
  extraction: {
    vendor_name: string; invoice_no: string; issue_date: string; due_date: string | null; period: string | null;
    registration_number: string | null; bank_account?: BankAccount | null; lines: Line[]; total_incl_tax: number;
  };
  flags: Flag[];
  actions: Action[];
  rationale: string;
}
export interface Review {
  verdict: '一次確認済み' | '異議あり';
  findings: { invoice_key: string | null; severity: Severity; message: string }[];
  reviewer_model: string;
}
export interface Plan { plan_id: string; processing_date: string; items: PlanItem[]; review: Review | null }

export interface RunSummary { run_id: string; started_at: string; state: RunState; reason: string }
export interface Run extends RunSummary {
  plan?: Plan; plan_hash?: string; creator_model?: string | null;
  decided_by?: string | null; decided_at?: string | null; reject_reason?: string | null;
}

type Rec<T> = T & { invoice_key: string; execution_id: string };
export interface AuditRow {
  id: string; at: string; run_id: string; actor: string; action: string; target: string; detail: Record<string, unknown>;
}
export interface Records {
  journals: Rec<JournalPayload>[];
  payments: Rec<PaymentPayload>[];
  email_drafts: Rec<{ to: string; body: string }>[];
  duplicates: Rec<{ invoice_no: string; duplicate_of: string }>[];
  audit: AuditRow[];
}

export interface Api {
  user: string;
  demo: boolean;
  runs(): Promise<RunSummary[]>;
  run(id: string): Promise<Run>;
  start(): Promise<RunSummary>;
  approve(run: Run, viewed: string[]): Promise<void>;
  reject(run: Run, reason: string): Promise<void>;
  invoiceUrl(runId: string, key: string): Promise<string>;
  records(): Promise<Records>;
  signOut(): void;
}
