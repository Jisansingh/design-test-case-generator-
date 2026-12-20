import { createContext, useContext, useState, useCallback, useEffect } from 'react'

const WorkspaceContext = createContext(null)
const SETTINGS_STORAGE_KEY = 'ai-testing-studio-settings'

function applyTheme(darkTheme) {
  const theme = darkTheme === false ? 'light' : 'dark'
  document.documentElement.setAttribute('data-theme', theme)
}

export function WorkspaceProvider({ children }) {
  const [projects, setProjects] = useState([])
  const [reports, setReports] = useState([])
  const [currentProject, setCurrentProject] = useState(null)
  const [settings, setSettings] = useState(() => {
    try {
      const parsed = JSON.parse(localStorage.getItem(SETTINGS_STORAGE_KEY)) || {}
      // Ignore legacy dark_theme=false from pre-Phase-C Settings unless explicitly set in v2
      const darkTheme = parsed.theme_explicit === true ? parsed.dark_theme !== false : true
      return {
        default_language: 'cpp',
        ...parsed,
        dark_theme: darkTheme,
      }
    } catch {
      return { default_language: 'cpp', dark_theme: true }
    }
  })

  useEffect(() => {
    applyTheme(settings.dark_theme)
  }, [settings.dark_theme])

  const saveSettings = useCallback((updates) => {
    setSettings((prev) => {
      const next = { ...prev, ...updates }
      localStorage.setItem(SETTINGS_STORAGE_KEY, JSON.stringify(next))
      applyTheme(next.dark_theme)
      return next
    })
  }, [])

  const value = {
    projects,
    setProjects,
    reports,
    setReports,
    currentProject,
    setCurrentProject,
    settings,
    saveSettings,
  }

  return (
    <WorkspaceContext.Provider value={value}>
      {children}
    </WorkspaceContext.Provider>
  )
}

export function useWorkspace() {
  const ctx = useContext(WorkspaceContext)
  if (!ctx) throw new Error('useWorkspace must be used within WorkspaceProvider')
  return ctx
}
