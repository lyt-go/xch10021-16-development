import { request } from './client'

export type ComponentMap = Record<string, { filename: string; content: string; sha256: string }>

export type Publication = {
  id: number
  sea_area: string
  version: string
  status: '已发布' | '已撤回'
  published_at: string
  published_by: string
  supersedes_version: string | null
  change_note: string
  boundary_polygon: number[][]
  crs: string
  tidal_datum: string
  components: ComponentMap
  withdrawn_at: string | null
  withdraw_reason: string | null
}

export type IncludedChart = {
  sea_area: string
  publication_id: number
  version: string
  boundary_polygon: number[][]
  crs: string
  tidal_datum: string
  component_files: Record<string, string>
  component_sha256: Record<string, string>
  restricted: boolean
  restriction: string
}

export type MissingArea = { sea_area: string; reason_code: string; reason: string }

export type Receipt = {
  receipt_id: string
  package_id: string
  voyage_id: number
  voyage_no: string
  requested_by: string
  downloaded_at: string
  area_versions: Record<string, string>
  status: '有效' | '已补发' | '已撤回'
  superseded_by: string | null
  note: string
}

export type Manifest = {
  package_id: string
  voyage_id: number
  voyage_no: string
  built_at: string
  built_by: string
  included: IncludedChart[]
  missing_areas: MissingArea[]
  package_sha256: string
}

export type ChecklistArea = {
  sea_area: string
  restriction: string
  restricted: boolean
  downloaded_version: string | null
  publication_id: number | null
  current_status: string
  change_flag: string
  missing_reason: string | null
}

export type DepartureChecklist = {
  voyage_id: number
  voyage_no: string
  confirmed_at: string
  areas: ChecklistArea[]
  receipts: (Receipt & { downloaded_at: string })[]
  latest_package_id: string | null
  restricted_areas: { sea_area: string; restriction: string }[]
}

async function call<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await request(path, init)
  if (!response.ok) {
    let detail = `接口返回 ${response.status}`
    try {
      const body = await response.json()
      if (body?.detail) detail = body.detail
    } catch {
      // 非 JSON 错误体，保留默认说明。
    }
    throw new Error(detail)
  }
  return (await response.json()) as T
}

const jsonPost = <T>(path: string, body: unknown = {}): Promise<T> =>
  call<T>(path, { method: 'POST', body: JSON.stringify(body) })

export const chartPackApi = {
  seedDemo: () => jsonPost<{ ok: boolean; message: string }>('/api/chart-pack/demo/seed'),

  listPublications: (seaArea?: string) =>
    call<{ items: Publication[]; total: number }>(
      `/api/chart-pack/publications${seaArea ? `?sea_area=${encodeURIComponent(seaArea)}` : ''}`,
    ),

  publish: (payload: {
    sea_area: string
    version: string
    boundary_polygon: number[][]
    crs: string
    tidal_datum: string
    components: Record<string, string>
    published_by: string
    change_note: string
  }) => jsonPost<{ ok: boolean; message: string; entry: Publication }>(
    '/api/chart-pack/publications', payload),

  withdraw: (publicationId: number, reason: string) =>
    jsonPost<{ ok: boolean; affected_receipts: Receipt[] }>(
      `/api/chart-pack/publications/${publicationId}/withdraw`, { reason }),

  getAuthorization: (voyageId: number) =>
    call<{ voyage_id: number; voyage_no: string; confirmed_at: string; tasks: unknown[] }>(
      `/api/chart-pack/authorizations/${voyageId}`),

  buildPackage: (voyageId: number, requestedBy: string) =>
    jsonPost<{ ok: boolean; manifest: Manifest; receipt: Receipt; download_url: string }>(
      '/api/chart-pack/packages', { voyage_id: voyageId, requested_by: requestedBy }),

  reissuePackage: (voyageId: number, requestedBy: string) =>
    jsonPost<{ ok: boolean; manifest: Manifest; receipt: Receipt; download_url: string }>(
      '/api/chart-pack/packages/reissue',
      { voyage_id: voyageId, requested_by: requestedBy }),

  listReceipts: (voyageId?: number) =>
    call<{ items: Receipt[]; total: number }>(
      `/api/chart-pack/receipts${voyageId ? `?voyage_id=${voyageId}` : ''}`),

  departureChecklist: (voyageId: number) =>
    call<DepartureChecklist>(
      `/api/chart-pack/voyages/${voyageId}/departure-checklist`),

  verifyLocal: (packageId: string) =>
    jsonPost<{
      ok: boolean
      verdict: '通过' | '不通过'
      area_versions: Record<string, string>
      issues: { code: string; message: string }[]
    }>('/api/chart-pack/verify-local', { package_id: packageId }),

  downloadUrl: (packageId: string) =>
    `/api/chart-pack/packages/${packageId}/download`,
}
