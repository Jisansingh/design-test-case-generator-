import axios from 'axios'

const api = axios.create({
  baseURL: '/api',
})

export async function generateCode(design, language = null, projectName = null) {
  const body = { design }
  if (language) body.language = language
  if (projectName) body.project_name = projectName
  const { data } = await api.post('/generate-code', body)
  return data
}

export async function generateTests(design, projectName = null) {
  const body = { design }
  if (projectName) body.project_name = projectName
  const { data } = await api.post('/generate-tests', body)
  return data
}

export async function executeTests(design, projectName = null) {
  const body = { design }
  if (projectName) body.project_name = projectName
  const { data } = await api.post('/execute-tests', body)
  return data
}

export async function generateReport(design, projectName = null) {
  const body = { design }
  if (projectName) body.project_name = projectName
  const { data } = await api.post('/generate-report', body)
  return data
}

export async function downloadReport(design, projectName = null) {
  const body = { design }
  if (projectName) body.project_name = projectName
  const response = await api.post('/download-report', body, { responseType: 'blob' })
  return response.data
}

export async function analyzeCrash() {
  const { data } = await api.post('/analyze-crash')
  return data
}

export async function analyzeUserCrash(code, language, projectName = null) {
  const body = { code, language }
  if (projectName) body.project_name = projectName
  const { data } = await api.post('/analyze-user-crash', body)
  return data
}

export async function analyzeCrashReport(backtrace, options = {}) {
  const body = { backtrace, ...options }
  const { data } = await api.post('/analyze-crash-report', body)
  return data
}

export async function getProjects() {
  const { data } = await api.get('/projects')
  return data
}

export async function getProject(name) {
  const { data } = await api.get(`/projects/${encodeURIComponent(name)}`)
  return data
}

export async function deleteProject(name) {
  const { data } = await api.delete(`/projects/${encodeURIComponent(name)}`)
  return data
}

export async function deleteAllProjects() {
  const { data } = await api.delete('/projects')
  return data
}

export async function getProjectFiles(name) {
  const { data } = await api.get(`/projects/${encodeURIComponent(name)}/files`)
  return data
}

export async function getProjectTimeline(name) {
  const { data } = await api.get(`/projects/${encodeURIComponent(name)}/timeline`)
  return data
}

export async function getProjectFile(name, fileName) {
  const { data } = await api.get(`/projects/${encodeURIComponent(name)}/file/${encodeURIComponent(fileName)}`)
  return data
}

export async function runProgram(code, language, projectName = null) {
  const body = { code, language }
  if (projectName) body.project_name = projectName
  const { data } = await api.post('/run-program', body)
  return data
}

export async function getReports() {
  const { data } = await api.get('/reports')
  return data
}

export async function getReport(name) {
  const { data } = await api.get(`/reports/${encodeURIComponent(name)}`)
  return data
}

export async function deleteReport(name) {
  const { data } = await api.delete(`/reports/${encodeURIComponent(name)}`)
  return data
}

export async function uploadRepository(file, onProgress) {
  const formData = new FormData()
  formData.append('file', file)
  const { data } = await api.post('/upload-repository', formData, {
    onUploadProgress: onProgress,
  })
  return data
}

export async function getRepositories() {
  const { data } = await api.get('/repositories')
  return data
}

export async function getRepository(id) {
  const { data } = await api.get(`/repositories/${encodeURIComponent(id)}`)
  return data
}

export async function deleteRepository(id) {
  const { data } = await api.delete(`/repositories/${encodeURIComponent(id)}`)
  return data
}

export async function analyzeRepository(id) {
  const { data } = await api.post(`/repositories/${encodeURIComponent(id)}/analyze`)
  return data
}

export async function indexRepository(id) {
  const { data } = await api.post(`/repositories/${encodeURIComponent(id)}/index`)
  return data
}

export async function getRepositoryTree(id) {
  const { data } = await api.get(`/repositories/${encodeURIComponent(id)}/tree`)
  return data
}

export async function getSourceFile(id, path) {
  const { data } = await api.get(`/repositories/${encodeURIComponent(id)}/source-file`, {
    params: { path },
  })
  return data
}

export async function getFileContext(id, path) {
  const { data } = await api.get(`/repositories/${encodeURIComponent(id)}/context`, {
    params: { path },
  })
  return data
}

export async function generateRepositoryTests(id, selectedFiles) {
  const { data } = await api.post(`/repositories/${encodeURIComponent(id)}/generate-tests`, {
    selected_files: selectedFiles,
  })
  return data
}

export async function executeRepositoryTests(id, selectedFiles, testCases, testCasesMap) {
  const body = { selected_files: selectedFiles }
  if (testCasesMap) {
    body.test_cases_map = testCasesMap
  } else {
    body.test_cases = testCases
  }
  const { data } = await api.post(`/repositories/${encodeURIComponent(id)}/execute-tests`, body)
  return data
}

export async function generateRepositoryReport(id, selectedFiles, executionResults) {
  const body = { selected_files: selectedFiles }
  if (executionResults) body.execution_results = executionResults
  const { data } = await api.post(`/repositories/${encodeURIComponent(id)}/generate-report`, body)
  return data
}

// Phase B & D Verification API (/verification/*)

export async function getVerificationConfig() {
  const { data } = await api.get('/verification/config')
  return data
}

export async function getVerificationFixtures() {
  const { data } = await api.get('/verification/fixtures')
  return data
}

export async function getVerificationInventory({ fixture = null, repositoryId = null } = {}) {
  const params = {}
  if (fixture) params.fixture = fixture
  else if (repositoryId) params.repository_id = repositoryId
  const { data } = await api.get('/verification/inventory', { params })
  return data
}

export async function startVerificationRun({
  fixture,
  functionName,
  coverage = true,
  sanitizers = true,
  staticAnalysis = true,
}) {
  const { data } = await api.post('/verification/runs', {
    fixture,
    function: functionName,
    coverage,
    sanitizers,
    static: staticAnalysis,
  })
  return data
}

export async function listVerificationRuns(limit = 20) {
  const { data } = await api.get('/verification/runs', { params: { limit } })
  return data
}

export async function getVerificationRun(jobId) {
  const { data } = await api.get(`/verification/runs/${encodeURIComponent(jobId)}`)
  return data
}

export async function startMutationRun(jobId) {
  const { data } = await api.post(`/verification/runs/${encodeURIComponent(jobId)}/mutations`)
  return data
}

export async function listRunMutations(jobId) {
  const { data } = await api.get(`/verification/runs/${encodeURIComponent(jobId)}/mutations`)
  return data
}

export async function getMutationRun(mutationId) {
  const { data } = await api.get(`/verification/mutations/${encodeURIComponent(mutationId)}`)
  return data
}

export async function downloadVerificationReportMarkdown(jobId) {
  const response = await api.get(
    `/verification/runs/${encodeURIComponent(jobId)}/report/markdown`,
    { responseType: 'blob' }
  )
  return response.data
}

export async function downloadVerificationReportJson(jobId) {
  const response = await api.get(
    `/verification/runs/${encodeURIComponent(jobId)}/report`,
    { responseType: 'blob' }
  )
  return response.data
}

export default api
