import { fmt } from '../api'

export const Score = ({ v, sm }) => (
  <div className={'score' + (sm ? ' sm' : '')} style={{ '--v': v ?? 0 }} title="Score out of 100">
    <span>{v == null ? '–' : Math.round(v)}</span>
  </div>
)

const REC = { PROCEED: 'green', REVIEW: 'amber', REJECT: 'red' }
export const Rec = ({ r }) => r ? <span className={'badge ' + REC[r]}>{r === 'REJECT' ? 'REJECT (suggested)' : r}</span> : null

const GRADE = { 'Strong fit': 'green', Promising: 'yellow', Marginal: 'amber', 'Weak fit': 'red' }
export const Grade = ({ g }) => g ? <span className={'badge ' + (GRADE[g] || '')}>{g}</span> : null

const STATUS = { done: 'green', completed: 'green', reused: 'green', failed: 'red', running: 'amber', queued: 'grey',
  preparing: 'amber', requested: 'yellow', planned: '', in_progress: 'amber', assigned: '', unassigned: 'grey', pending: 'grey', skipped: 'grey' }
export const Status = ({ s }) => <span className={'badge ' + (STATUS[s] ?? '')}>{(s || '').replace('_', ' ')}</span>

export const Alert = ({ kind = 'info', children }) => children ? <div className={'alert ' + kind}>{children}</div> : null
export const Spinner = () => <span className="spinner" />
export const Empty = ({ children }) => <div className="empty">{children}</div>
export const Err = ({ e }) => e ? <Alert kind="err">{e.message || String(e)}</Alert> : null

export function Breakdown({ items }) {
  if (!items?.length) return null
  return (
    <table>
      <thead><tr><th>Factor</th><th>Weight</th><th style={{ width: 140 }}>Score</th><th>Adds</th></tr></thead>
      <tbody>
        {items.map((b) => (
          <tr key={b.key}>
            <td>
              <b>{b.label}</b>
              <div className="muted" style={{ fontSize: '.82rem', margin: '.2rem 0' }}>{b.explanation}</div>
              <details>
                <summary className="muted" style={{ cursor: 'pointer', fontSize: '.8rem' }}>Inputs & sources</summary>
                <table style={{ marginTop: '.3rem' }}>
                  <tbody>
                    {b.inputs.map((i, k) => (
                      <tr key={k}>
                        <td style={{ fontSize: '.82rem' }}>{i.label}</td>
                        <td style={{ fontSize: '.82rem' }}><b>{i.value == null ? 'n/a' : fmt.num(i.value, 2)}</b></td>
                        <td style={{ fontSize: '.78rem' }} className="muted">
                          {i.curve_score != null && <>→ {Math.round(i.curve_score)}/100 · </>}
                          {i.source?.includes('MOCK') ? <span className="mock">{i.source}</span> : i.source}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </details>
            </td>
            <td>{Math.round(b.weight * 100)}%</td>
            <td><div className="row"><div className="bar" style={{ flex: 1 }}><i style={{ width: b.score + '%' }} /></div>{Math.round(b.score)}</div></td>
            <td><b>+{b.contribution.toFixed(1)}</b></td>
          </tr>
        ))}
      </tbody>
      <tfoot><tr><td colSpan={3} style={{ textAlign: 'right' }}><b>Total</b></td>
        <td><b>{items.reduce((a, b) => a + b.contribution, 0).toFixed(1)}</b></td></tr></tfoot>
    </table>
  )
}

export function Narrative({ text, source, check }) {
  if (!text) return null
  const llm = source?.startsWith('llm')
  return (
    <div className="card" style={{ background: 'var(--purple-50)' }}>
      <div className="row between">
        <h3>Summary</h3>
        <span className={'badge ' + (llm ? '' : 'grey')} title={check?.note || ''}>
          {llm ? `AI-written · numbers verified (${check?.checked_numbers ?? 0})` : source === 'template' ? 'Rule-based summary' : source}
        </span>
      </div>
      <p style={{ margin: 0, whiteSpace: 'pre-wrap', lineHeight: 1.5 }}>{text}</p>
      {source?.includes('rejected') && (
        <small>The AI draft was discarded because it contained numbers not present in the data: {check?.unknown_numbers?.join(', ')}</small>
      )}
    </div>
  )
}

export function Sources({ items }) {
  if (!items?.length) return null
  return (
    <div className="card">
      <h3>Data used</h3>
      <table><tbody>
        {items.map((s, i) => (
          <tr key={i}>
            <td>{/SYNTHETIC|MOCK/.test(s.name) ? <span className="mock">{s.name}</span> : s.name}<div className="muted" style={{ fontSize: '.8rem' }}>{s.detail}</div></td>
            <td className="muted" style={{ whiteSpace: 'nowrap', fontSize: '.82rem' }}>{s.fetched_at ? fmt.date(s.fetched_at) : ''}</td>
          </tr>
        ))}
      </tbody></table>
    </div>
  )
}
