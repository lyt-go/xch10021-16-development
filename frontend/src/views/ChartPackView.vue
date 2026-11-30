<template>
  <section class="page chart-pack-page" data-testid="chart-pack-page">
    <header class="page-head">
      <div>
        <h2>航次作业图包</h2>
        <p class="page-desc">
          按航次边界授权整版发布与打包：边界图层、图例、潮位基准、坐标参考必须同版次，
          图包可随船下载并离线核验，回执可定位到具体包。
        </p>
      </div>
      <div class="page-actions">
        <button class="btn" type="button" data-testid="seed-demo" @click="seedDemo">
          载入东滩演示数据
        </button>
        <button class="btn primary" type="button" data-testid="open-publish" @click="openPublish">
          发布新版图件
        </button>
      </div>
    </header>

    <p v-if="message" class="inline-message" :class="messageKind" data-testid="message">
      {{ message }}
    </p>

    <div class="cp-grid">
      <!-- 航次与出航清单 -->
      <article class="cp-card">
        <h3>出航清单（航次 {{ voyageId }}）</h3>
        <div class="cp-toolbar">
          <button class="btn" type="button" data-testid="load-checklist" @click="loadChecklist">
            重新打开出航清单
          </button>
          <button class="btn primary" type="button" data-testid="build-package" @click="buildPackage">
            申请下载作业图包
          </button>
          <button class="btn" type="button" data-testid="reissue-package" @click="reissuePackage">
            按现行版次补发
          </button>
        </div>

        <table v-if="checklist" class="data-table" data-testid="checklist-table">
          <thead>
            <tr>
              <th>任务海区</th>
              <th>领用版次</th>
              <th>版次现状</th>
              <th>补发/撤回影响</th>
              <th>受限地段</th>
              <th>缺图原因</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="area in checklist.areas" :key="area.sea_area" :data-flag="area.change_flag">
              <td>{{ area.sea_area }}</td>
              <td>{{ area.downloaded_version ?? '—' }}</td>
              <td>{{ area.current_status }}</td>
              <td>
                <span class="flag" :class="flagClass(area.change_flag)">{{ area.change_flag }}</span>
              </td>
              <td>{{ area.restricted ? area.restriction : '—' }}</td>
              <td>{{ area.missing_reason ?? '—' }}</td>
            </tr>
          </tbody>
        </table>

        <h4>领用回执（关联边界授权与实际下载版次）</h4>
        <table v-if="checklist" class="data-table" data-testid="receipt-table">
          <thead>
            <tr>
              <th>回执编号</th>
              <th>图包编号</th>
              <th>下载时间</th>
              <th>状态</th>
              <th>海区版次</th>
              <th>说明</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="receipt in checklist.receipts" :key="receipt.receipt_id">
              <td class="mono">{{ receipt.receipt_id }}</td>
              <td class="mono">
                <a :href="downloadHref(receipt.package_id)" data-testid="receipt-package-link">
                  {{ receipt.package_id }}
                </a>
              </td>
              <td>{{ receipt.downloaded_at }}</td>
              <td>
                <span class="flag" :class="receiptClass(receipt.status)">{{ receipt.status }}</span>
              </td>
              <td>
                <span v-for="(version, area) in receipt.area_versions" :key="area" class="version-chip">
                  {{ area }}：{{ version }}
                </span>
              </td>
              <td>{{ receipt.note || '—' }}</td>
            </tr>
          </tbody>
        </table>
      </article>

      <!-- 已发布版次 -->
      <article class="cp-card">
        <h3>已发布版次（同版次四件套）</h3>
        <button class="btn" type="button" @click="loadPublications">刷新版次</button>
        <div v-for="pub in publications" :key="pub.id" class="pub-item" :data-status="pub.status">
          <div class="pub-head">
            <strong>{{ pub.sea_area }} · {{ pub.version }}</strong>
            <span class="flag" :class="pub.status === '已发布' ? 'ok' : 'warn'">{{ pub.status }}</span>
          </div>
          <p class="pub-meta">
            发布人 {{ pub.published_by }} ｜ 替代 {{ pub.supersedes_version ?? '无' }} ｜ {{ pub.change_note }}
          </p>
          <p class="pub-meta">坐标参考：{{ pub.crs }}</p>
          <p class="pub-meta">潮位基准：{{ pub.tidal_datum }}</p>
          <ul class="component-list">
            <li v-for="kind in componentKinds" :key="kind">
              {{ kind }}
              <code class="mono">{{ pub.components[kind]?.sha256.slice(0, 12) }}…</code>
            </li>
          </ul>
          <button
            v-if="pub.status === '已发布'"
            class="link"
            type="button"
            :data-testid="`withdraw-${pub.id}`"
            @click="withdraw(pub.id)"
          >
            撤回该版次
          </button>
          <p v-else class="pub-meta">撤回原因：{{ pub.withdraw_reason }}</p>
        </div>
        <p v-if="!publications.length" class="empty-state">尚无发布版次，先载入演示数据或发布新版。</p>
      </article>
    </div>

    <!-- 离线核验 -->
    <article class="cp-card">
      <h3>离线核验（船上断网可复核版次与允许作业范围）</h3>
      <div class="cp-toolbar">
        <select v-model="verifyPackageId" data-testid="verify-select">
          <option value="" disabled>选择图包</option>
          <option v-for="receipt in receiptOptions" :key="receipt.package_id" :value="receipt.package_id">
            {{ receipt.package_id }}（{{ receipt.voyage_no }}）
          </option>
        </select>
        <button class="btn primary" type="button" data-testid="run-verify" @click="runVerify">
          执行离线核验
        </button>
      </div>
      <div v-if="verifyResult" class="verify-box" data-testid="verify-result">
        <p>
          核验结论：
          <span class="flag" :class="verifyResult.verdict === '通过' ? 'ok' : 'danger'">
            {{ verifyResult.verdict }}
          </span>
        </p>
        <p>实际领用版次：
          <span v-for="(version, area) in verifyResult.area_versions" :key="area" class="version-chip">
            {{ area }}：{{ version }}
          </span>
        </p>
        <ul v-if="verifyResult.issues.length" class="issue-list">
          <li v-for="issue in verifyResult.issues" :key="issue.code" class="issue-item">
            <code class="mono">{{ issue.code }}</code> {{ issue.message }}
          </li>
        </ul>
        <p v-else class="ok-text">边界图层、图例、潮位基准、坐标参考均对回同一已发布版次，未发现混装或越界。</p>
      </div>
    </article>

    <!-- 发布弹窗 -->
    <div v-if="showPublish" class="modal-backdrop" data-testid="publish-modal">
      <form class="modal wide" @submit.prevent="submitPublish">
        <h3>发布新版图件（四类配套同版次）</h3>
        <label class="create-field">
          <span>海域</span>
          <input v-model="publishForm.sea_area" data-testid="publish-sea" required />
        </label>
        <label class="create-field">
          <span>版次号</span>
          <input v-model="publishForm.version" data-testid="publish-version" required />
        </label>
        <label class="create-field">
          <span>坐标参考</span>
          <input v-model="publishForm.crs" data-testid="publish-crs" required />
        </label>
        <label class="create-field">
          <span>潮位基准</span>
          <input v-model="publishForm.tidal_datum" data-testid="publish-datum" required />
        </label>
        <label class="create-field">
          <span>范围线 GeoJSON 顶点（[经度,纬度] 数组）</span>
          <textarea
            v-model="publishForm.boundary_text"
            rows="4"
            data-testid="publish-boundary"
            required
          ></textarea>
        </label>
        <label v-for="kind in componentKinds" :key="kind" class="create-field">
          <span>{{ kind }}文件内容</span>
          <textarea v-model="publishForm.components[kind]" rows="2" :data-testid="`publish-component-${kind}`" required></textarea>
        </label>
        <label class="create-field">
          <span>变更说明</span>
          <input v-model="publishForm.change_note" data-testid="publish-note" />
        </label>
        <div class="page-actions">
          <button class="btn" type="button" @click="showPublish = false">取消</button>
          <button class="btn primary" type="submit" data-testid="submit-publish">确认发布</button>
        </div>
      </form>
    </div>
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue'

import {
  chartPackApi,
  type DepartureChecklist,
  type Publication,
  type Receipt,
} from '@/api/chart-pack'

const VOYAGE_ID = 501
const voyageId = VOYAGE_ID
const componentKinds = ['边界图层', '图例', '潮位基准', '坐标参考'] as const

const publications = ref<Publication[]>([])
const checklist = ref<DepartureChecklist | null>(null)
const receipts = ref<Receipt[]>([])
const message = ref('')
const messageKind = ref<'ok' | 'err'>('ok')
const showPublish = ref(false)
const verifyPackageId = ref('')
const verifyResult = ref<{
  verdict: '通过' | '不通过'
  area_versions: Record<string, string>
  issues: { code: string; message: string }[]
} | null>(null)

const emptyComponents = (): Record<string, string> =>
  Object.fromEntries(componentKinds.map((kind) => [kind, '']))

const publishForm = reactive({
  sea_area: '东滩',
  version: '',
  crs: 'EPSG:4547 CGCS2000 / 3-degree Gauss-Kruger CM 123E',
  tidal_datum: '理论最低潮面 LAT',
  boundary_text: '[[121.95,31.50],[122.08,31.50],[122.08,31.53],[122.05,31.53],[122.05,31.58],[121.95,31.58]]',
  components: emptyComponents(),
  change_note: '',
})

const receiptOptions = computed(() => receipts.value)

function flash(text: string, kind: 'ok' | 'err' = 'ok') {
  message.value = text
  messageKind.value = kind
}

function flagClass(flag: string): string {
  if (flag.includes('撤回') || flag.includes('缺图')) return 'danger'
  if (flag.includes('补发')) return 'warn'
  if (flag.includes('一致')) return 'ok'
  return 'warn'
}

function receiptClass(status: string): string {
  if (status === '有效') return 'ok'
  if (status === '已撤回') return 'danger'
  return 'warn'
}

function downloadHref(packageId: string): string {
  return chartPackApi.downloadUrl(packageId)
}

async function seedDemo() {
  try {
    const result = await chartPackApi.seedDemo()
    flash(result.message)
    await Promise.all([loadPublications(), loadChecklist(), loadReceipts()])
  } catch (error) {
    flash(error instanceof Error ? error.message : '演示数据载入失败', 'err')
  }
}

async function loadPublications() {
  try {
    const result = await chartPackApi.listPublications()
    publications.value = result.items
  } catch (error) {
    flash(error instanceof Error ? error.message : '版次读取失败', 'err')
  }
}

async function loadReceipts() {
  try {
    const result = await chartPackApi.listReceipts()
    receipts.value = result.items
  } catch (error) {
    flash(error instanceof Error ? error.message : '回执读取失败', 'err')
  }
}

async function loadChecklist() {
  try {
    checklist.value = await chartPackApi.departureChecklist(voyageId)
  } catch (error) {
    flash(error instanceof Error ? error.message : '出航清单读取失败', 'err')
  }
}

async function buildPackage() {
  try {
    const result = await chartPackApi.buildPackage(voyageId, '导航员 陈屿')
    flash(`图包 ${result.manifest.package_id} 已生成，回执 ${result.receipt.receipt_id}`)
    await Promise.all([loadChecklist(), loadReceipts()])
    verifyPackageId.value = result.manifest.package_id
  } catch (error) {
    flash(error instanceof Error ? error.message : '图包生成失败', 'err')
  }
}

async function reissuePackage() {
  try {
    const result = await chartPackApi.reissuePackage(voyageId, '导航员 陈屿')
    flash(`补发图包 ${result.manifest.package_id} 已生成，旧回执已标记为已补发`)
    await Promise.all([loadChecklist(), loadReceipts(), loadPublications()])
    verifyPackageId.value = result.manifest.package_id
  } catch (error) {
    flash(error instanceof Error ? error.message : '补发失败', 'err')
  }
}

async function withdraw(publicationId: number) {
  try {
    const result = await chartPackApi.withdraw(publicationId, '范围线更正，旧版停止使用')
    flash(`版次已撤回，影响回执 ${result.affected_receipts.length} 份`)
    await Promise.all([loadPublications(), loadChecklist(), loadReceipts()])
  } catch (error) {
    flash(error instanceof Error ? error.message : '撤回失败', 'err')
  }
}

async function runVerify() {
  if (!verifyPackageId.value) {
    flash('请先选择要核验的图包', 'err')
    return
  }
  try {
    verifyResult.value = await chartPackApi.verifyLocal(verifyPackageId.value)
    flash(`离线核验完成：${verifyResult.value.verdict}`)
  } catch (error) {
    flash(error instanceof Error ? error.message : '核验失败', 'err')
  }
}

function openPublish() {
  publishForm.components = emptyComponents()
  showPublish.value = true
}

async function submitPublish() {
  let boundary_polygon: number[][]
  try {
    boundary_polygon = JSON.parse(publishForm.boundary_text) as number[][]
  } catch {
    flash('范围线不是合法的 JSON 顶点数组', 'err')
    return
  }
  try {
    const result = await chartPackApi.publish({
      sea_area: publishForm.sea_area,
      version: publishForm.version,
      boundary_polygon,
      crs: publishForm.crs,
      tidal_datum: publishForm.tidal_datum,
      components: { ...publishForm.components },
      published_by: '制图员 周岚',
      change_note: publishForm.change_note,
    })
    flash(result.message)
    showPublish.value = false
    await loadPublications()
  } catch (error) {
    flash(error instanceof Error ? error.message : '发布失败', 'err')
  }
}

onMounted(() => {
  void loadPublications()
  void loadReceipts()
  void loadChecklist()
})
</script>
