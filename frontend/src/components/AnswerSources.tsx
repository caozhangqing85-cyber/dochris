import { Link } from 'react-router-dom'
import type { ManifestItem, QueryResponse } from '@/types'
import SourceReader from './SourceReader'

const channels: Record<string, string> = { summary: '摘要', concept: '概念', vector: '语义片段' }

export default function AnswerSources({ result, files }: { result: QueryResponse; files: ManifestItem[] }) {
  const citations = result.citations ?? []
  const unresolved = result.unresolved_refs ?? []
  return (
    <section className="answer-sources" aria-label="引用来源">
      <div className="section-row">
        <h2>引用来源 · {citations.length}</h2>
        <Link to="/quality">检查资料质量</Link>
      </div>
      {unresolved.length > 0 && (
        <p className="review-warning" role="status">未匹配来源 {unresolved.join('、')}，请核对相关结论。此回答不会写入候选区。</p>
      )}
      {citations.length === 0 && !unresolved.length && (
        <p>回答没有标明可核对的引用。可切换到「相关文档」查看检索结果。</p>
      )}
      {citations.map(c => {
        const file = c.manifest_id && files.find(f => f.id === c.manifest_id)
        // Only the adjacent paragraph can be a verbatim quotation. A generated
        // paraphrase must never be presented as an exact span of source text.
        const marker = `[${c.ref}]`
        const offset = result.answer?.indexOf(marker) ?? -1
        const paragraph = offset > 0 ? result.answer?.slice(0, offset).trim().split('\n').at(-1)?.trim() : ''
        return (
          <article key={c.ref}>
            <strong>[{c.ref}] {file ? file.title : c.manifest_id || '未关联原文'}</strong>
            <p>{channels[c.channel] || c.channel} · {c.source === 'wiki' ? 'Wiki' : c.source === 'outputs' ? '编译结果' : c.source}
              {file && <> · {file.id}{file.quality_score != null && <> · 质量分 {file.quality_score}</>}</>}
            </p>
            {c.manifest_id
              ? <SourceReader key={c.manifest_id + (c.source_hash || '')} id={c.manifest_id} sourceHash={c.source_hash} quotation={paragraph} />
              : <p>此条引用缺少文档编号，无法定位到原文。</p>}
          </article>
        )
      })}
    </section>
  )
}
