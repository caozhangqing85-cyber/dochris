import { useEffect, useId, useRef, useState } from 'react'
import { BookOpen, ChevronUp } from 'lucide-react'
import { getSourcePreview, type SourcePreview } from '@/lib/api'

/** Only request original text after an explicit action. Never render it as HTML or Markdown. */
export default function SourceReader({ id, sourceHash, quotation }: {
  id: string
  sourceHash?: string | null
  quotation?: string
}) {
  const region = useId()
  const mark = useRef<HTMLElement>(null)
  const [open, setOpen] = useState(false)
  const [preview, setPreview] = useState<SourcePreview | null>(null)
  const [error, setError] = useState('')
  const controller = useRef<AbortController | null>(null)

  useEffect(() => () => controller.current?.abort(), [])

  const quote = quotation && quotation.length >= 6 ? quotation : ''
  const start = quote && preview ? preview.text.indexOf(quote) : -1
  useEffect(() => {
    if (open && start >= 0) mark.current?.scrollIntoView({ block: 'nearest' })
  }, [open, start])

  async function toggle() {
    controller.current?.abort()
    setOpen(!open)
    setError('')
    setPreview(null)
    if (open) return
    const current = new AbortController()
    controller.current = current
    try {
      const next = await getSourcePreview(id, current.signal, sourceHash)
      if (next.id !== id || (sourceHash && next.sha256 !== sourceHash)) throw new Error('文档编号或版本不匹配，请重新查询。')
      if (!current.signal.aborted) setPreview(next)
    } catch (e) {
      if (!current.signal.aborted) setError(e instanceof Error ? e.message : '无法读取原文')
    }
  }

  return (
    <div className="source-reader">
      <button type="button" onClick={toggle} aria-expanded={open} aria-controls={region}>
        {open ? <ChevronUp size={15} /> : <BookOpen size={15} />}
        {open ? '收起原文' : '核对原文'}
      </button>
      <div id={region} hidden={!open}>
        {open && (preview ? (
          <>
            <p>{preview.filename} · 与导入内容一致 · SHA-256 <span title={preview.sha256}>{preview.sha256.slice(0, 12)}…</span></p>
            {quotation && <p>{start >= 0 ? '已标出与回答逐字匹配的原文。' : '未定位到逐字匹配的段落，请对照原文判断。'}</p>}
            <pre tabIndex={0} aria-label={preview.filename}>{start >= 0 ? (
              <>{preview.text.slice(0, start)}<mark ref={mark}>{quote}</mark>{preview.text.slice(start + quote.length)}</>
            ) : preview.text || '原文为空'}</pre>
          </>
        ) : <p role="status">{error || '正在读取原文…'}</p>)}
      </div>
    </div>
  )
}
