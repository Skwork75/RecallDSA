import { useEffect, useMemo, useState } from 'react'
import Editor from '@monaco-editor/react'
import { Link, useLocation, useParams } from 'react-router-dom'
import toast from 'react-hot-toast'
import { useAuth } from './context/useAuth.js'
import './CodeEditorPage.css'

const statusLabels = {
  accepted: 'Accepted',
  samples_passed: 'Samples Passed',
  executed: 'Executed',
  wrong_answer: 'Wrong Answer',
  syntax_error: 'Syntax Error',
  runtime_error: 'Runtime Error',
  time_limit_exceeded: 'Time Limit Exceeded',
  memory_limit_exceeded: 'Memory Limit Exceeded',
  execution_error: 'Execution Error',
}

function formatValue(value) {
  return typeof value === 'string' ? value : JSON.stringify(value, null, 2)
}

function problemText(description) {
  if (!description) return 'No problem statement has been added yet.'
  return new DOMParser().parseFromString(description, 'text/html').body.textContent?.trim() || 'No problem statement has been added yet.'
}

export default function CodeEditorPage() {
  const { id } = useParams()
  const location = useLocation()
  const { user, authenticatedRequest } = useAuth()
  const [problem, setProblem] = useState(null)
  const [code, setCode] = useState('')
  const [customInput, setCustomInput] = useState('')
  const [activeTab, setActiveTab] = useState('cases')
  const [result, setResult] = useState(null)
  const [loadedProblemId, setLoadedProblemId] = useState(null)
  const [pageError, setPageError] = useState('')
  const [draftError, setDraftError] = useState('')
  const [busy, setBusy] = useState('')
  const [executionError, setExecutionError] = useState('')
  const draftKey = `recalldsa-code-draft:${user?.id || 'user'}:${id}`
  const assessmentReturnPath = typeof location.state?.returnTo === 'string'
    && /^\/assessments\/\d+$/.test(location.state.returnTo)
    ? location.state.returnTo
    : null
  const backLink = assessmentReturnPath
    ? { pathname: assessmentReturnPath, state: location.state.returnState }
    : `/problems/${id}`

  useEffect(() => {
    let active = true
    authenticatedRequest(`/api/problems/${id}/editor/`)
      .then((data) => {
        if (!active) return
        setProblem(data)
        let draft = null
        try {
          draft = window.localStorage.getItem(draftKey)
        } catch {
          setDraftError('Browser storage is unavailable; your draft will not persist after leaving this page.')
        }
        setCode(draft ?? data.starter_code ?? '')
        const firstCase = data.samples?.[0]?.input_data
        setCustomInput(data.execution_config?.mode === 'stdio'
          ? (typeof firstCase === 'string' ? firstCase : '')
          : (firstCase === undefined ? '' : JSON.stringify(firstCase, null, 2)))
        setPageError('')
      })
      .catch((error) => {
        if (active) setPageError(error.message)
      })
      .finally(() => {
        if (active) setLoadedProblemId(id)
      })
    return () => { active = false }
  }, [authenticatedRequest, draftKey, id])

  const statement = useMemo(() => problemText(problem?.description), [problem?.description])
  const saveDraft = (value) => {
    setCode(value)
    try {
      window.localStorage.setItem(draftKey, value)
      setDraftError('')
    } catch {
      setDraftError('Could not save this draft in browser storage.')
    }
  }

  const resetCode = () => {
    const starterCode = problem?.starter_code || ''
    saveDraft(starterCode)
    toast.success('Code reset to the problem template')
  }

  const copyCode = async () => {
    try {
      await navigator.clipboard.writeText(code)
      toast.success('Code copied')
    } catch {
      toast.error('Clipboard access is unavailable in this browser.')
    }
  }

  const execute = async (endpoint, mode) => {
    setBusy(mode)
    setExecutionError('')
    setResult(null)
    setActiveTab('results')
    try {
      let payload = { code }
      if (mode === 'custom') {
        let inputData = customInput
        if (problem.execution_config?.mode !== 'stdio') {
          try {
            inputData = JSON.parse(customInput)
          } catch {
            throw new Error('Custom function input must be valid JSON.')
          }
        }
        payload = { ...payload, input_data: inputData }
      }
      const response = await authenticatedRequest(`/api/problems/${id}/${endpoint}/`, {
        method: 'POST',
        body: JSON.stringify(payload),
      })
      setResult(response)
      if (mode === 'submit' && response.all_passed) {
        toast.success('Accepted — problem marked solved')
        window.dispatchEvent(new Event('recalldsa:problem-solved'))
      }
    } catch (error) {
      setExecutionError(error.message)
    } finally {
      setBusy('')
    }
  }

  if (loadedProblemId !== id) return <main className="route-page code-page-state"><div className="empty-state">Loading coding workspace...</div></main>
  if (pageError) return <main className="route-page code-page-state"><div className="empty-state error-state" role="alert">{pageError}</div></main>
  if (!problem) return null

  return (
    <main className="code-workspace">
      <header className="code-workspace-header">
        <div><Link className="back-link" to={backLink}>{assessmentReturnPath ? '← Back to assessment' : '← Problem overview'}</Link><h1>{problem.title}</h1></div>
        <span className={`code-difficulty ${problem.difficulty.toLowerCase()}`}>{problem.difficulty}</span>
      </header>

      <div className="code-workspace-columns">
        <section className="code-problem-panel" aria-label="Problem description">
          <div className="code-panel-heading"><h2>Description</h2><a href={problem.link} rel="noreferrer" target="_blank">Original problem ↗</a></div>
          <div className="code-problem-description">{statement}</div>
          <h3>Examples</h3>
          {problem.samples.length === 0 && <p className="code-muted">No sample cases have been added yet.</p>}
          {problem.samples.map((testCase, index) => (
            <article className="code-example" key={testCase.id}>
              <strong>{testCase.name || `Example ${index + 1}`}</strong>
              <span>Input</span><pre>{formatValue(testCase.input_data)}</pre>
              <span>Expected output</span><pre>{formatValue(testCase.expected_output)}</pre>
            </article>
          ))}
        </section>

        <section className="code-editor-panel" aria-label="Python code editor">
          <div className="code-editor-toolbar">
            <span className="code-language">Python 3</span>
            <div className="code-editor-actions">
              <button className="code-action-button" onClick={copyCode} type="button">Copy</button>
              <button className="code-action-button" onClick={resetCode} type="button">Reset</button>
              <button className="code-run-button" disabled={Boolean(busy)} onClick={() => execute('run', 'run')} type="button">{busy === 'run' ? 'Running…' : 'Run Code'}</button>
              <button className="code-submit-button" disabled={Boolean(busy) || !problem.submission_ready} onClick={() => execute('submit', 'submit')} title={!problem.submission_ready ? 'Add two sample cases and one hidden case before enabling submission.' : ''} type="button">{busy === 'submit' ? 'Submitting…' : 'Submit Solution'}</button>
            </div>
          </div>
          <div className="code-monaco-container">
            <Editor
              height="100%"
              language="python"
              onChange={(value) => saveDraft(value ?? '')}
              options={{
                automaticLayout: true,
                autoClosingBrackets: 'always',
                autoIndent: 'full',
                bracketPairColorization: { enabled: true },
                formatOnPaste: true,
                formatOnType: true,
                insertSpaces: true,
                lineNumbers: 'on',
                minimap: { enabled: false },
                scrollBeyondLastLine: false,
                tabSize: 4,
                wordWrap: 'on',
              }}
              theme="vs-dark"
              value={code}
            />
          </div>
          {draftError && <p className="code-draft-warning" role="status">{draftError}</p>}

          <section className="code-bottom-panel">
            <div className="code-tabs" role="tablist" aria-label="Code output panels">
              <button aria-selected={activeTab === 'cases'} onClick={() => setActiveTab('cases')} role="tab" type="button">Test Cases</button>
              <button aria-selected={activeTab === 'custom'} onClick={() => setActiveTab('custom')} role="tab" type="button">Custom Input</button>
              <button aria-selected={activeTab === 'results'} onClick={() => setActiveTab('results')} role="tab" type="button">Results</button>
            </div>
            <div className="code-tab-content">
              {activeTab === 'cases' && <p>{problem.samples.length ? `${problem.samples.length} visible sample cases. Hidden cases are only evaluated when you submit.` : 'No visible sample test cases are configured.'}</p>}
              {activeTab === 'custom' && (
                <div className="code-custom-input">
                  <textarea aria-label="Custom input" onChange={(event) => setCustomInput(event.target.value)} placeholder={problem.execution_config?.mode === 'stdio' ? 'Enter standard input' : 'Enter JSON arguments'} value={customInput} />
                  <button className="code-run-button" disabled={Boolean(busy)} onClick={() => execute('custom-run', 'custom')} type="button">{busy === 'custom' ? 'Running…' : 'Run Custom Input'}</button>
                </div>
              )}
              {activeTab === 'results' && (
                <div className="code-results">
                  {executionError && <p className="code-execution-error" role="alert">{executionError}</p>}
                  {!executionError && !result && <p>Run the samples or submit your solution to see per-case results.</p>}
                  {result && <><div className={`code-overall-result ${result.status}`}><strong>{statusLabels[result.status] || result.status}</strong><span>{result.runtime_ms ?? 0} ms{result.memory_kb ? ` · ${Math.round(result.memory_kb / 1024)} MB` : ''}</span></div>
                    {(result.results || []).map((testCase) => (
                      <article className={`code-case-result ${testCase.status}`} key={`${testCase.case}-${testCase.name}`}>
                        <div><strong>{testCase.name || `Test ${testCase.case}`}</strong><span>{statusLabels[testCase.status] || testCase.status}</span></div>
                        {testCase.message && <p>{testCase.message}</p>}
                        {testCase.error && <p className="code-error-detail">{testCase.error.type}{testCase.error.line ? ` · Line ${testCase.error.line}` : ''}: {testCase.error.message}</p>}
                        {!testCase.is_hidden && testCase.your_output !== undefined && <div className="code-output-comparison"><section><small>Your output</small><pre>{formatValue(testCase.your_output)}</pre></section>{testCase.expected_output !== undefined && <section><small>Expected output</small><pre>{formatValue(testCase.expected_output)}</pre></section>}</div>}
                      </article>
                    ))}
                  </>}
                </div>
              )}
            </div>
          </section>
        </section>
      </div>
    </main>
  )
}
