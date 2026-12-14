import { useEffect, useState, useCallback } from 'react'
import { Link } from 'react-router-dom'
import { FolderOpen, Files, Search, ListChecks, RefreshCw, ArrowRight, BookOpenCheck } from 'lucide-react'
import { getStatus } from '@/lib/api'
import { classifyRequestError, type RequestErrorInfo } from '@/lib/errors'
import { withMinDelay } from '@/lib/utils'
import type { StatusResponse } from '@/types'
import PageHeader from '@/components/ui/PageHeader'
import RequestErrorState from '@/components/ui/RequestErrorState'
import SectionHeader from '@/components/ui/SectionHeader'

export default function DashboardPage() {
  const [data, setData] = useState<StatusResponse | null>(null)
  const [loading, setLoading] = useState(true)
  const [loadError, setLoadError] = useState<RequestErrorInfo | null>(null)
  const [refreshMsg, setRefreshMsg] = useState('')

  const load = useCallback(async () => {
    setLoading(true); setLoadError(null)
    try { setData(await withMinDelay(getStatus())); return true }
    catch (e) { setLoadError(classifyRequestError(e)); return false }
    finally { setLoading(false) }
  }, [])

  useEffect(() => {
    let cancelled = false
    const loadInitial = async () => {
      try {
        const nextData = await withMinDelay(getStatus())
        if (cancelled) return
        setData(nextData)
        setLoadError(null)
      } catch (e) {
        if (!cancelled) setLoadError(classifyRequestError(e))
      } finally {
        if (!cancelled) setLoading(false)
      }
    }
    void loadInitial()
    return () => { cancelled = true }
  }, [])

  const handleRefresh = async () => {
    const ok = await load()
    setRefreshMsg(ok ? '已刷新' : '刷新失败')
    setTimeout(() => setRefreshMsg(''), 2000)
  }

  if (loadError) return (
    <div className="page-container" style={{ padding: 'var(--space-12) var(--space-10)', maxWidth: '100%', margin: '0 auto' }}>
      <PageHeader title="仪表盘" description="Dochris 知识库系统" />
      <RequestErrorState error={loadError} onRetry={load} retrying={loading} />
    </div>
  )

  const m = data?.manifests
  const c = data?.config

  const ready = (m?.compiled ?? 0) + (m?.promoted_to_wiki ?? 0) + (m?.promoted ?? 0)
  const next = !m?.total
    ? { title: '从第一份资料开始', body: c?.model === 'offline-demo' ? '上传 examples/portfolio 里的两份笔记，试着查一查图书续借规则。' : '先上传一份笔记。编译后就能按内容提问，沿着引用核对原文。', label: '上传文件', path: '/files' }
    : m.ingested
      ? { title: `还有 ${m.ingested} 份资料待编译`, body: '编译会整理出摘要、要点和概念，完成后就可以提问。', label: '前往编译', path: '/compile' }
      : m.failed
        ? { title: `${m.failed} 份资料编译失败`, body: '先查看失败原因和原文，再决定是否重试。', label: '查看问题', path: '/quality' }
        : ready
          ? { title: `${ready} 份资料可以查询`, body: '用自己的话提问，打开引用，确认原文是否支持结论。', label: '去知识查询', path: '/query' }
          : { title: '查看资料处理进度', body: '文件处理完成后，可以按内容检索和提问。', label: '查看进度', path: '/compile' }
  const stats = [
    { label: '总文件', value: m?.total, icon: FolderOpen, path: '/files' },
    { label: '待编译', value: m?.ingested, icon: Files, path: '/compile' },
    { label: '可查询', value: m && ready, icon: Search, path: '/query' },
    { label: '低于阈值', value: m?.below_threshold, icon: ListChecks, path: '/quality' },
  ]

  return (
    <div className="page-container dashboard">
      <PageHeader title="仪表盘" description="个人知识库" actions={
        <button className="quiet-button" onClick={handleRefresh} disabled={loading}>
          <RefreshCw size={14} className={loading ? 'animate-spin' : ''} /> {refreshMsg || '刷新'}
        </button>
      } />
      <section className="next-action" aria-busy={!m}>
        <div>
          <span>下一步</span>
          <h2>{m ? next.title : '正在读取知识库…'}</h2>
          {m && <><p>{next.body}</p>
            <Link to={next.path}>{next.label} <ArrowRight size={16} /></Link>
          </>}
        </div>
        <div className="paper-stack" aria-hidden="true"><BookOpenCheck size={48} strokeWidth={1.4} /><i /><i /><i /></div>
      </section>
      <SectionHeader title="数据概览" />
      <div className="library-stats">
        {stats.map(({ label, icon: Icon, value, path }) => (
          <Link key={path} to={path}><Icon size={18} /><span>{label}</span><strong>{value ?? '—'}</strong></Link>
        ))}
      </div>
      {m && (m.failed > 0 || !!m.below_threshold) &&
        <Link className="review-warning section-row" to="/quality">
          <span>{[m.failed && `${m.failed} 份编译失败`, m.below_threshold && `${m.below_threshold} 份低于 ${c?.min_quality_score} 分`].filter(Boolean).join('，')}</span>
          核对问题资料 →
        </Link>}
      {c && (
        <details className="library-config">
          <summary>系统配置 · {c.model || '未选择模型'}</summary>
          <dl>
            <dt>查询模型</dt><dd>{c.query_model || c.model || '未设置'}</dd>
            <dt>质量阈值</dt><dd>{c.min_quality_score} 分</dd>
            <dt>工作区</dt><dd>{c.model === 'offline-demo' ? '临时演示目录' : c.workspace}</dd>
            <dt>版本</dt><dd>{data.version}</dd>
          </dl>
          <Link className="workflow-link" to="/settings">系统设置</Link>
        </details>
      )}
    </div>
  )
}
