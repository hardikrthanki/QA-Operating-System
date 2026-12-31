import { cx } from '../../lib/ui'
import { bugLine, RESULT_LABELS } from './types'
import type { UatResult, UatRole } from './types'

const PARTS: UatResult[] = ['pass', 'fail', 'improve', 'info', 'blocked']

/** One card per role with its counts. Clicking a count opens those checks. */
export function UatRoles({ roles, onOpen }: { roles: UatRole[]; onOpen: (role: string, result?: UatResult) => void }) {
  return <div className="uat-roles">
    {roles.map(row => <div key={row.role} className="uat-role">
      <button type="button" className="uat-role-head" onClick={() => onOpen(row.role)}>
        <b>{row.role}</b><small>{row.total} checks · {Math.round(row.pass * 100 / row.total)}% passed</small>
      </button>
      <div className="uat-role-bar" aria-hidden="true">
        {PARTS.filter(name => row[name] > 0).map(name => <i key={name} className={`uat-${name}`} style={{ flexGrow: row[name] }} />)}
      </div>
      <div className="uat-role-counts">
        {PARTS.filter(name => name !== 'blocked' || row.blocked > 0).map(name =>
          <button key={name} type="button" disabled={!row[name]} className={cx('uat-role-count', `uat-${name}`)} onClick={() => onOpen(row.role, name)}
            aria-label={`${row.role}: ${row[name]} ${RESULT_LABELS[name]}`}>
            <b>{row[name]}</b><span>{name === 'info' ? 'Observations' : RESULT_LABELS[name]}</span>
          </button>)}
      </div>
      <small className="uat-role-bugs">Bugs: {bugLine(row)}</small>
    </div>)}
  </div>
}
