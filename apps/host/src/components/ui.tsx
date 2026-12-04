import { tr } from '../lib/i18n';
/**
 * Strata primitives.
 *
 * Shadcn/ui components under the existing export names. The legacy `st-*`
 * class names stay on the elements that still carry them so screen styles in
 * the `legacy` CSS layer keep working while the app is migrated.
 */
import { createContext, useContext, useId, type AriaAttributes, type CSSProperties, type ReactNode } from 'react';
import { cn } from 'cn';
import { userError } from '../lib/format';
import { plainFailure } from '../lib/plain-errors';
import { dismissActionError, dismissToast, holdToast, releaseToast, useStore } from '../lib/store';
import { Alert, AlertDescription, AlertTitle } from '@/components/ui/alert';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Card, CardHeader } from '@/components/ui/card';
import { Dialog as DialogRoot, DialogContent, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog';
import { Progress } from '@/components/ui/progress';
import { Select as SelectRoot, SelectContent, SelectItem, SelectTrigger } from '@/components/ui/select';
/* -------------------------------------------------------------------- icon */
export type IconName = 'pause' | 'play' | 'activity' | 'plus' | 'shield' | 'computer'
// Authored for the shell: see docs/design-system-notes.md.
 | 'panel' | 'search' | 'sliders' | 'folder' | 'folder-plus' | 'file' | 'ellipsis' | 'pencil' | 'pin' | 'x' | 'attach' | 'bolt' | 'branch' | 'chat' | 'check' | 'chevron' | 'clock' | 'copy' | 'cpu' | 'disk' | 'download' | 'error' | 'experts' | 'gauge' | 'gpu' | 'image' | 'info' | 'expand' | 'contract' | 'layers' | 'models' | 'skills' | 'engine' | 'family-qwen' | 'model-file' | 'link' | 'memory' | 'mic' | 'moon' | 'new-chat' | 'refresh' | 'send' | 'settings' | 'stop' | 'sun' | 'thermometer' | 'thinking' | 'tool' | 'trash' | 'warning';
export function Icon({ name, size, className, style, }: {
    name: IconName;
    size?: number;
    className?: string;
    style?: CSSProperties;
}) {
    return (<svg className={cn('st-icon shrink-0', className)} style={{ width: size, height: size, ...style }} aria-hidden="true" focusable="false">
      <use href={`/icons/sprite.svg#i-${name}`}/>
    </svg>);
}
/* ------------------------------------------------------------------ button */
type BtnProps = AriaAttributes & {
    children?: ReactNode;
    variant?: 'primary' | 'secondary' | 'danger' | 'ghost';
    size?: 'sm' | 'md' | 'lg';
    icon?: IconName;
    iconRight?: IconName;
    block?: boolean;
    title?: string;
    disabled?: boolean;
    active?: boolean;
    type?: 'button' | 'submit';
    onClick?: () => void;
    className?: string;
};
const buttonVariant = { primary: 'default', secondary: 'secondary', danger: 'destructive', ghost: 'ghost' } as const;
export function Btn({ children, variant = 'secondary', size = 'md', icon, iconRight, block, title, disabled, active, type = 'button', onClick, className, ...aria }: BtnProps) {
    return (<Button {...aria} type={type} title={tr(title)} disabled={disabled} onClick={onClick} variant={buttonVariant[variant]} size={size === 'sm' ? 'sm' : size === 'lg' ? 'lg' : 'default'} aria-pressed={active} className={cn('st-btn', `st-btn--${variant}`, size === 'sm' && 'st-btn--sm', size === 'lg' && 'st-btn--lg', block && 'st-btn--block w-full', active && 'st-btn--active bg-accent text-accent-foreground', className)}>
      {tr(icon ? <Icon name={icon}/> : null)}
      {tr(children)}
      {tr(iconRight ? <Icon name={iconRight}/> : null)}
    </Button>);
}
export function IconBtn({ name, title, onClick, disabled, active, size = 19, }: {
    name: IconName;
    title: string;
    onClick?: () => void;
    disabled?: boolean;
    /** Renders in the pressed state — used by the sidebar's search toggle. */
    active?: boolean;
    size?: number;
}) {
    return (<Button type="button" variant="ghost" size="icon" className={cn('st-btn st-btn--icon', active && 'is-on bg-accent text-accent-foreground')} aria-pressed={active} title={tr(title)} aria-label={tr(title)} onClick={onClick} disabled={disabled}>
      <Icon name={name} size={size}/>
    </Button>);
}
/* ------------------------------------------------------------------- panel */
export function Panel({ children, className, pad, }: {
    children: ReactNode;
    className?: string;
    pad?: boolean;
    accent?: boolean;
}) {
    return <Card className={cn('st-card gap-0 rounded-xl py-0 shadow-sm', pad ? 'p-5' : 'st-card--flush overflow-hidden p-0', className)}>{tr(children)}</Card>;
}
export function PanelHead({ title, sub, right, icon, }: {
    title: ReactNode;
    sub?: ReactNode;
    right?: ReactNode;
    icon?: IconName;
}) {
    return (<CardHeader className="st-card__head flex flex-row items-center gap-3 space-y-0 border-b px-5 py-4">
      {tr(icon ? <Icon name={icon} size={18} className="st-card__headicon text-muted-foreground"/> : null)}
      <div className="col min-w-0 flex-1">
        {/* A real h3 so the document has an outline below the h2 section heads;
            styled exactly as before. */}
        <h3 className="h4 text-base leading-none font-semibold tracking-tight">{tr(title)}</h3>
        {tr(sub ? <div className="small muted mt-1 text-sm text-muted-foreground">{tr(sub)}</div> : null)}
      </div>
      {tr(right)}
    </CardHeader>);
}
/* -------------------------------------------------------------------- pill */
export function Pill({ children, tone = 'plain', dot, badge, className, }: {
    children: ReactNode;
    tone?: 'plain' | 'accent' | 'info' | 'warn' | 'danger';
    dot?: boolean;
    /** `badge` renders the smaller badge treatment instead of the status pill. */
    badge?: boolean;
    className?: string;
}) {
    const toneClass = {
        plain: undefined,
        accent: badge ? 'st-badge--generating' : 'st-pill--accent',
        info: badge ? 'st-badge--reading' : 'st-pill--info',
        warn: badge ? 'st-badge--queued' : 'st-pill--warn',
        danger: badge ? 'st-badge--error' : 'st-pill--danger',
    }[tone];
    const toneStyle = {
        plain: 'border-border bg-secondary/60 text-secondary-foreground',
        accent: 'border-transparent bg-brand/10 text-brand',
        info: 'border-transparent bg-sky-500/10 text-sky-700 dark:text-sky-300',
        warn: 'border-transparent bg-amber-500/10 text-amber-700 dark:text-amber-300',
        danger: 'border-transparent bg-destructive/10 text-destructive',
    }[tone];
    return (<Badge variant="outline" className={cn(badge ? 'st-badge' : 'st-pill', toneClass, toneStyle, 'h-[30px] gap-2 px-3 text-[13px] font-medium tabular-nums', badge && 'h-6 px-2 py-0 text-xs', className)}>
      {tr(dot && !badge ? <span className="st-pill__dot size-2 rounded-full bg-current"/> : null)}
      {tr(children)}
    </Badge>);
}
/* --------------------------------------------------------------------- bar */
export function Bar({ value, tone = 'accent', size, indeterminate, label = 'Progress', }: {
    value: number;
    tone?: 'accent' | 'info' | 'warn' | 'danger';
    size?: 'sm' | 'lg';
    indeterminate?: boolean;
    label?: string;
}) {
    const toneStyle = {
        accent: 'bg-brand',
        info: 'bg-sky-500',
        warn: 'bg-amber-500',
        danger: 'bg-destructive',
    }[tone];
    return (<Progress value={indeterminate ? undefined : Math.max(0, Math.min(100, value))} data-tone={tone === 'accent' ? undefined : tone} aria-label={tr(label)} className={cn('st-progress h-2 rounded-full border-0 bg-secondary', size === 'sm' && 'st-progress--sm h-1.5', size === 'lg' && 'st-progress--lg h-3')} indicatorClassName={cn('st-progress__bar', toneStyle, indeterminate && 'w-1/3 animate-[strata-progress_1.2s_ease-in-out_infinite]')}/>);
}
/* ---------------------------------------------------------------- segments */
export function Seg<T extends string>({ value, options, onChange, ariaLabel, panelId, }: {
    value: T;
    /** `title` explains a label that has to stay short to fit the control. */
    options: {
        value: T;
        label: string;
        icon?: IconName;
        title?: string;
        disabled?: boolean;
    }[];
    onChange: (v: T) => void;
    ariaLabel?: string;
    /** Supply the associated panel ID for actual tabs; omit for segmented values. */
    panelId?: string;
}) {
    return (<div className="st-tabs inline-flex flex-wrap items-center gap-1 rounded-lg border bg-muted p-1" role={panelId ? 'tablist' : 'radiogroup'} aria-label={tr(ariaLabel)}>
      {tr(options.map((o) => (<button key={o.value} type="button" role={panelId ? 'tab' : 'radio'} id={panelId ? `${panelId}-tab-${o.value}` : undefined} className={cn('st-tab inline-flex h-8 items-center gap-2 rounded-md px-3 text-sm font-medium text-muted-foreground transition-colors hover:text-foreground disabled:pointer-events-none disabled:opacity-50', value === o.value && 'bg-background text-foreground shadow-sm')} aria-checked={panelId ? undefined : value === o.value} aria-selected={panelId ? value === o.value : undefined} aria-controls={panelId} disabled={o.disabled} tabIndex={value === o.value ? 0 : -1} onKeyDown={e => {
                if (!['ArrowRight', 'ArrowLeft', 'ArrowDown', 'ArrowUp', 'Home', 'End'].includes(e.key))
                    return;
                e.preventDefault();
                const available = options.map((item, index) => ({ item, index })).filter(({ item }) => !item.disabled);
                const at = available.findIndex(({ item }) => item === o);
                const nextAt = e.key === 'Home' ? 0 : e.key === 'End' ? available.length - 1 : (at + (e.key === 'ArrowRight' || e.key === 'ArrowDown' ? 1 : -1) + available.length) % available.length;
                const next = available[nextAt]?.index;
                if (next === undefined)
                    return;
                onChange(options[next].value);
                (e.currentTarget.parentElement?.children[next] as HTMLElement)?.focus();
            }} title={tr(o.title)} onClick={() => onChange(o.value)}>
          {tr(o.icon ? <Icon name={o.icon}/> : null)}{tr(o.label)}
        </button>)))}
    </div>);
}
/* ------------------------------------------------------------------- steps */
export interface StepDef {
    n: number;
    label: string;
}
export function Steps({ steps, current }: {
    steps: StepDef[];
    current: number;
}) {
    return (<div className="setup-progress"><p className="steps-current small text-xs text-muted-foreground">{tr("Step ")}{tr(current)}{tr(" of ")}{tr(steps.length)} · {tr(steps.find(s => s.n === current)?.label)}</p><div className="steps flex flex-wrap gap-1.5" role="list" aria-label={tr("Setup progress")}>
      {tr(steps.map((s) => {
            const state = s.n < current ? 'done' : s.n === current ? 'active' : 'todo';
            return (<div key={s.n} className={cn('step flex items-center gap-2 rounded-md px-2 py-1 text-xs text-muted-foreground', state === 'active' && 'bg-secondary font-medium text-foreground')} data-state={state} role="listitem" 
            /* Omitted rather than "false" when not current: the attribute is
               supposed to mark one thing, and a query for it should find one. */
            aria-current={state === 'active' ? 'step' : undefined}>
            <span className="step__n font-medium tabular-nums">{tr(s.n)}</span>
            <span>·</span>
            <span>{tr(s.label)}</span>
          </div>);
        }))}
    </div></div>);
}
/* ------------------------------------------------------------------ fields */
const FieldContext = createContext<{
    label: string;
    description?: string;
} | null>(null);
export function Field({ label, hint, impact, children, wide, }: {
    label: ReactNode;
    hint?: ReactNode;
    /** What the current value actually costs. Shown where the choice is made
     *  rather than only in a summary elsewhere on the screen. */
    impact?: ReactNode;
    children: ReactNode;
    wide?: boolean;
}) {
    const id = useId();
    return (<FieldContext.Provider value={{ label: `${id}-label`, description: hint || impact ? `${id}-description` : undefined }}>
    <div className="field flex flex-wrap items-center gap-4 border-t py-3 first:border-t-0" role="group" aria-labelledby={`${id}-label`}>
      <div className="field__main min-w-0 flex-1">
        <div className="field__label text-sm font-medium" id={`${id}-label`}>{tr(label)}</div>
        <div id={`${id}-description`}>
          {tr(hint ? <div className="field__hint mt-1 text-sm text-muted-foreground">{tr(hint)}</div> : null)}
          {tr(impact ? <div className="field__impact mt-1 text-xs text-muted-foreground">{tr(impact)}</div> : null)}
        </div>
      </div>
      <div className={cn('field__control w-full sm:w-[260px]', wide && 'field__control--wide sm:w-[360px]')}>{tr(children)}</div>
    </div>
    </FieldContext.Provider>);
}
const EMPTY_SELECT_VALUE = '__strata_empty__';
export function Select<T extends string>({ value, valueSuffix, options, onChange, ariaLabel, disabled = false, menuSize = 'standard', menuMinWidth, menuWidth, menuClassName, optionIcon, singleLine = false, translateLabels = true, }: {
    value: T;
    valueSuffix?: ReactNode;
    /** Keep custom names and font families verbatim. */
    translateLabels?: boolean;
    /** `title` explains a label that has to stay short to fit the control. */
    options: {
        value: T;
        label: string;
        title?: string;
        disabled?: boolean;
    }[];
    onChange: (v: T) => void;
    ariaLabel?: string;
    disabled?: boolean;
    menuSize?: 'standard' | 'comfortable';
    menuMinWidth?: number;
    /** Override popup width while keeping the trigger unchanged. */
    menuWidth?: number;
    menuClassName?: string;
    optionIcon?: (value: T) => IconName;
    singleLine?: boolean;
}) {
    const field = useContext(FieldContext);
    const current = options.find((o) => o.value === value);
    const optionLabel = (label: string) => translateLabels ? tr(label) : label;
    return (<SelectRoot value={value === '' ? EMPTY_SELECT_VALUE : value} onValueChange={(next) => onChange((next === EMPTY_SELECT_VALUE ? '' : next) as T)} disabled={disabled}>
      <SelectTrigger className={cn('st-input select select__trigger h-9 w-fit', field && 'w-full')} aria-label={tr(ariaLabel)} aria-labelledby={ariaLabel ? undefined : field?.label} aria-describedby={field?.description}>
        <span className="select__value truncate">{valueSuffix ? <><span>{optionLabel(current?.label ?? '')}</span>{valueSuffix}</> : optionLabel(current?.label ?? '')}</span>
      </SelectTrigger>
      <SelectContent position="popper" sideOffset={6} className={cn('select__pop z-[var(--layer-dialog-popover)]', menuSize === 'comfortable' && 'select__pop--comfortable', singleLine && 'select__pop--single-line', menuClassName)} style={{ minWidth: menuWidth ?? menuMinWidth, width: menuWidth }}>
        {options.map((o) => (<SelectItem key={o.value} value={o.value === '' ? EMPTY_SELECT_VALUE : o.value} disabled={o.disabled} title={o.title ? tr(o.title) : singleLine ? optionLabel(o.label) : undefined} className={cn('select__opt', menuSize === 'comfortable' && 'py-2.5', singleLine && 'whitespace-nowrap')}>
          {optionIcon ? <span className="select__option-icon mr-2 inline-flex"><Icon name={optionIcon(o.value)} size={20}/></span> : null}
          <span className={cn('select__option-label', singleLine && 'truncate')}>{optionLabel(o.label)}</span>
        </SelectItem>))}
      </SelectContent>
    </SelectRoot>);
}
/** One modal surface for confirmations and narrow-screen inspectors. */
export function Dialog({ open, title, onClose, children, actions, headerActions, compact = false, sheet = false, wide = false, hideTitle = false, className }: {
    open: boolean;
    title: ReactNode;
    onClose: () => void;
    children: ReactNode;
    actions?: ReactNode;
    headerActions?: ReactNode;
    compact?: boolean;
    sheet?: boolean;
    wide?: boolean;
    hideTitle?: boolean;
    className?: string;
}) {
    return (<DialogRoot open={open} onOpenChange={(next) => { if (!next)
        onClose(); }}>
      <DialogContent showCloseButton={false} aria-describedby={undefined} overlayClassName="z-[var(--layer-dialog)]" className={cn('dialog-surface z-[var(--layer-dialog)] flex max-h-[calc(100dvh-3rem)] w-[calc(100vw-2rem)] flex-col gap-0 overflow-hidden rounded-xl p-0 sm:max-w-[560px]', sheet && 'sm:max-w-[680px]', wide && 'sm:max-w-[1240px]', compact && 'sm:max-w-[480px]', className)}>
        <DialogHeader className="dialog-head flex flex-row items-center justify-between gap-3 space-y-0 border-b px-6 py-4 text-left">
          <DialogTitle className={cn('h3 text-lg leading-none font-semibold tracking-tight', hideTitle && 'sr-only')}>{tr(title)}</DialogTitle>
          <div className="dialog-head__actions flex items-center gap-2">{tr(headerActions)}<IconBtn name="x" title={typeof title === 'string' ? tr("Close {0}", [title]) : tr("Close")} onClick={onClose}/></div>
        </DialogHeader>
        <div className="dialog-body min-h-0 flex-1 overflow-auto p-6">{tr(children)}</div>
        {tr(actions ? <DialogFooter className="dialog-actions flex flex-row flex-wrap justify-end gap-2 border-t p-4">{tr(actions)}</DialogFooter> : null)}
      </DialogContent>
    </DialogRoot>);
}
/* ------------------------------------------------------------------- empty */
export function Empty({ icon = 'info', title, body, action, }: {
    icon?: IconName;
    title: string;
    body?: ReactNode;
    action?: ReactNode;
}) {
    return (<div className="empty flex flex-col items-center gap-3 px-6 py-10 text-center">
      <span className="empty__icon grid size-10 place-items-center rounded-full bg-muted text-muted-foreground">
        <Icon name={icon} size={22}/>
      </span>
      <div className="empty__title text-base font-semibold">{tr(title)}</div>
      {tr(body ? (<div className="small muted max-w-[460px] text-sm text-muted-foreground">
          {tr(body)}
        </div>) : null)}
      {tr(action ? <div className="mt-1">{tr(action)}</div> : null)}
    </div>);
}
/* ------------------------------------------------------- failed actions ---
   One component for every failure a screen needs to report. The rule this
   encodes (plan 14): wherever a failure is reported, the surface that failed
   offers the retry — a toast may summarise but must not be the only record.
   Kept here so the treatment lands once rather than once per screen. */
export function ActionError() {
    const actionError = useStore((s) => s.actionError);
    if (!actionError)
        return null;
    return <div className="verror flex flex-wrap items-center gap-3"><ErrorNotice message={`${actionError.label}: ${userError(actionError.message)}`} onRetry={() => actionError.retry()}/><Btn variant="ghost" size="sm" onClick={() => dismissActionError()}>{tr("Dismiss")}</Btn></div>;
}
/* ------------------------------------------------------------------ toasts */
export function Toasts() {
    const toasts = useStore((s) => s.toasts);
    if (!toasts.length)
        return null;
    const iconFor = { success: 'check', info: 'info', warn: 'warning', error: 'error' } as const;
    const toneFor = {
        success: 'text-emerald-500',
        info: 'text-sky-500',
        warn: 'text-amber-500',
        error: 'text-destructive',
    } as const;
    return (<div className="st-toasts" aria-live="polite">
      {tr(toasts.map((t) => (<div key={t.id} className="st-toast st-toast--toned flex items-start gap-3 rounded-xl border bg-popover p-4 text-popover-foreground shadow-lg" data-tone={t.tone} data-leaving={t.leaving || undefined} onMouseEnter={() => holdToast(t.id)} onMouseLeave={() => releaseToast(t.id)} onFocusCapture={() => holdToast(t.id)} onBlurCapture={() => releaseToast(t.id)}>
          <span className={cn('st-toast__icon mt-0.5 inline-flex', toneFor[t.tone])}>
            <Icon name={iconFor[t.tone]} size={20}/>
          </span>
          <div className="min-w-0 flex-1">
            <div className="st-toast__title text-sm font-medium">{tr(t.title)}</div>
            {tr(t.body ? <div className="st-toast__body mt-0.5 text-sm text-muted-foreground">{tr(t.body)}</div> : null)}
          </div>
          <Button type="button" variant="ghost" size="icon-xs" onClick={() => dismissToast(t.id)} aria-label={tr("Dismiss")}>
            <Icon name="chevron" size={15} style={{ transform: 'rotate(90deg)' }}/>
          </Button>
        </div>)))}
    </div>);
}
/* ------------------------------------------------------------------ metric */
/**
 * A metric tile: the kit's `.st-metric` inside a card, which is how the design
 * reference lays out every number in the app.
 */
export function Metric({ label, value, unit, sub, icon, spark, compact, children, }: {
    label: string;
    value: ReactNode;
    unit?: string;
    sub?: ReactNode;
    icon?: IconName;
    spark?: ReactNode;
    /** Text values read better a step down from the stat size. */
    compact?: boolean;
    children?: ReactNode;
}) {
    return (<section className="st-card rounded-xl border bg-card p-5 text-card-foreground shadow-sm">
      <div className="st-metric flex flex-col gap-2">
        <div className="st-metric__label flex items-center gap-2 text-sm font-medium text-muted-foreground">
          {tr(icon ? <Icon name={icon} size={18}/> : null)}
          {tr(label)}
        </div>
        <div className={cn('st-metric__value text-3xl leading-none font-semibold tracking-tight tabular-nums', compact && 'st-metric__value--text text-lg font-medium')}>
          {tr(value)}
          {tr(unit ? <span className="st-metric__unit ml-1 text-sm font-normal text-muted-foreground">{tr(unit)}</span> : null)}
        </div>
        {tr(sub ? <div className="spec__sub text-xs text-muted-foreground">{tr(sub)}</div> : null)}
        {tr(children)}
        {tr(spark ? <div className="st-metric__spark text-brand">{tr(spark)}</div> : null)}
      </div>
    </section>);
}
/** A row of metric tiles. */
export function MetricGrid({ children, min = 200 }: {
    children: ReactNode;
    min?: number;
}) {
    return (<div className="metricgrid grid gap-3.5" style={{ gridTemplateColumns: `repeat(auto-fit, minmax(${min}px, 1fr))` }}>
      {tr(children)}
    </div>);
}
/** Shared, announced error with a cause and a concrete recovery action. */
export function ErrorNotice({ message, next, action, onRetry, detail }: {
    message: string;
    next?: string;
    action?: string;
    onRetry?: () => void;
    detail?: string;
}) {
    // A known failure is shown as a sentence and a next step; the original text stays under Details for experts.
    const plain = plainFailure(message);
    const known = plain.kind !== 'plain';
    const nextStep = known ? (plain.next ? tr(plain.next) : next) : next;
    const raw = detail ?? (known ? plain.detail : undefined);
    return (<Alert variant="destructive" className="error-notice flex items-start gap-3 rounded-lg border px-4 py-3"><Icon name="error" size={18} className="mt-0.5"/><div className="min-w-0 flex-1 space-y-1"><AlertTitle className="line-clamp-none text-sm font-medium">{tr(known ? plain.message : userError(message))}</AlertTitle>{tr(nextStep ? <AlertDescription className="text-sm text-muted-foreground">{tr(nextStep)}</AlertDescription> : null)}{tr(raw ? <details className="error-detail"><summary className="small cursor-pointer text-xs text-muted-foreground">{tr("Details")}</summary><pre className="small muted mt-1.5 max-h-[3.3em] overflow-y-auto font-mono text-xs break-words whitespace-pre-wrap">{raw}</pre></details> : null)}{tr(onRetry ? <div className="pt-1"><Btn size="sm" onClick={onRetry}>{tr(action ?? 'Try again')}</Btn></div> : null)}</div></Alert>);
}
export function PreviewBadge() { const demo = useStore(s => s.library?.mode === 'simulated'); return demo ? <Badge variant="outline" className="preview-badge border-transparent bg-brand/10 text-brand">{tr("Preview build")}</Badge> : null; }
