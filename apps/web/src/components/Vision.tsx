import { Check } from 'lucide-react'
import { BrandMark } from './BrandMark'

const steps = [
  { step: '1', title: 'Document', detail: 'Upload the specification, then settle its open questions and gaps.' },
  { step: '2', title: 'Requirements', detail: 'Approve the real rules, reject the rest. Clear lines can be approved in one click.' },
  { step: '3', title: 'Test design', detail: 'Run QA writes draft test cases for approved rules. Approve the ones worth running.' },
  { step: '4', title: 'Run Tests', detail: 'Run each approved test case, record the result, and export Excel.' },
]

export function Vision() {
  return <>
    <section className="panel about-hero">
      <BrandMark size={56} />
      <div>
        <div className="eyebrow">Personal Intelligent QA Operating System</div>
        <h2>PIOS</h2>
        <p>A local workspace that reads a specification, prepares requirements and test cases, and keeps the evidence on this computer.</p>
      </div>
    </section>
    <section className="panel">
      <div className="panel-heading"><div><h3>How to use PIOS</h3><p>Every project goes through four stages. Overview always tells you the next thing to do; project settings sit behind the gear next to the project name.</p></div></div>
      <div className="todo-list">
        {steps.map(item => <div className="todo-row static-row" key={item.step}><span>{item.step}</span><div><b>{item.title}</b><small>{item.detail}</small></div></div>)}
      </div>
    </section>
    <section className="panel about-notes">
      <div><Check size={15} /><span>Data stays on this device. Production websites stay blocked.</span></div>
      <div><Check size={15} /><span>Passwords and tokens are stored in Windows Credential Manager.</span></div>
      <div><Check size={15} /><span>Later stages such as Monitoring, shared Knowledge, and external tool integrations are reserved and are not part of daily use yet.</span></div>
    </section>
  </>
}
