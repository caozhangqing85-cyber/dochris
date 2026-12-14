import assert from 'node:assert/strict'
import { readFile } from 'node:fs/promises'
import test from 'node:test'

const sourceUrl = new URL('../src/pages/SettingsPage.tsx', import.meta.url)

test('SettingsPage identifies the backend status check and its limits', async () => {
  const source = await readFile(sourceUrl, 'utf8')
  const check = source.slice(source.indexOf('const handleTest ='), source.indexOf('const handleSaveAccessKey ='))
  assert.match(source, /测试后端连接/)
  assert.match(check, /await getStatus\(\)/)
  assert.match(check, /后端 API 可访问，未验证模型服务或模型密钥/)
  assert.doesNotMatch(check, /fetch\(|updateConfig\(|form\./)
})

test('SettingsPage explains which operations use the saved temperature', async () => {
  const source = await readFile(sourceUrl, 'utf8')
  assert.match(source, /aria-describedby="temperature-hint"/)
  assert.match(source, /仅用于检测编译配置变化[^\n]*不会改变编译和问答的生成温度/)
})

test('SettingsPage shows the service workspace without resubmitting it', async () => {
  const source = await readFile(sourceUrl, 'utf8')
  assert.match(source, /<input[^>]*readOnly[^>]*value=\{form\.workspace\}/)
  assert.match(source, /WORKSPACE[^\n]*重启/)
  assert.doesNotMatch(source, /u\.workspace\s*=/)
})

test('SettingsPage exposes a distinct Dochris gateway key control', async () => {
  const source = await readFile(sourceUrl, 'utf8')

  assert.match(source, /getApiAccessKey/)
  assert.match(source, /setApiAccessKey/)
  assert.match(source, /Dochris 服务访问/)
  assert.match(source, /网关访问密钥/)
  assert.match(source, /DOCHRIS_API_KEY/)
  assert.match(source, /handleSaveAccessKey/)
})

test('SettingsPage keeps the gateway key recovery control visible after auth failure', async () => {
  const source = await readFile(sourceUrl, 'utf8')

  assert.match(source, /loadError[\s\S]*renderAccessKeyCard\(\)[\s\S]*RequestErrorState/)
})

test('SettingsPage confirms manifest-wide schema mutations before API calls', async () => {
  const source = await readFile(sourceUrl, 'utf8')

  assert.match(source, /handleSchemaEnrich[\s\S]*window\.confirm\([\s\S]*manifest 关系元数据[\s\S]*enrichSchemaFromGraph\(\)/)
  assert.match(source, /handleAutoTag[\s\S]*window\.confirm\([\s\S]*人工标签会保留[\s\S]*autoTagSchema\(\)/)
  assert.match(source, /现有源文件不会被删除/)
  assert.match(source, /manifest 内容会发生变更/)
})
