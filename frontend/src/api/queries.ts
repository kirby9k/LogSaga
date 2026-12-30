/**
 * TanStack Query hooks for all LogSAGA API endpoints.
 * Each hook wraps a typed openapi-fetch call with appropriate staleTime.
 */

import { useMutation, useQuery, useQueryClient, useInfiniteQuery } from '@tanstack/react-query'
import { apiClient } from './client'

// ---------------------------------------------------------------------------
// Query key constants — centralised so invalidation is reliable
// ---------------------------------------------------------------------------
export const QK = {
  health: ['health'] as const,
  artworkStatus: ['artworkStatus'] as const,
  artworkMissing: ['artworkMissing'] as const,
  castStatus: ['castStatus'] as const,
  backupList: ['backupList'] as const,
  recent: (params: RecentParams) => ['recent', params] as const,
  sessions: (params: SessionsParams) => ['sessions', params] as const,
  inProgress: ['inProgress'] as const,
  shows: (params: ShowsParams) => ['shows', params] as const,
  showDetail: (id: number) => ['showDetail', id] as const,
  seasonDetail: (showId: number, season: number) => ['seasonDetail', showId, season] as const,
  movies: (params: MovieParams) => ['movies', params] as const,
  recentlyAdded: (params: RecentlyAddedParams) => ['recentlyAdded', params] as const,
  item: (id: number) => ['item', id] as const,
  stats: (days: number) => ['stats', days] as const,
  actor: (tmdbPersonId: number) => ['actor', tmdbPersonId] as const,
} as const

// ---------------------------------------------------------------------------
// Param types (mirrors query parameters from types.ts)
// ---------------------------------------------------------------------------
export interface RecentParams {
  limit?: number
  offset?: number
  type?: string | null
  status?: string | null
}

export interface SessionsParams {
  limit?: number
  offset?: number
  type?: string | null
  status?: string | null
  search?: string | null
  date_from?: string | null
  date_to?: string | null
}

// ---------------------------------------------------------------------------
// Helper: throw on API error
// ---------------------------------------------------------------------------
function assertOk<T>(data: T | undefined, error: unknown): T {
  if (error) throw new Error(String(error))
  return data!
}

// ---------------------------------------------------------------------------
// GET /api/health  — polled every 30 s
// ---------------------------------------------------------------------------
export function useHealth() {
  return useQuery({
    queryKey: QK.health,
    queryFn: async () => {
      const { data, error } = await apiClient.GET('/api/health')
      return assertOk(data, error)
    },
    staleTime: 30_000,
    refetchInterval: 30_000,
  })
}

// ---------------------------------------------------------------------------
// GET /api/recent
// ---------------------------------------------------------------------------
export function useRecent(params: RecentParams = {}) {
  return useQuery({
    queryKey: QK.recent(params),
    queryFn: async () => {
      const { data, error } = await apiClient.GET('/api/recent', {
        params: { query: params },
      })
      return assertOk(data, error)
    },
    staleTime: 30_000,
  })
}

// ---------------------------------------------------------------------------
// GET /api/recent — infinite (append) version for Recently Played page
// ---------------------------------------------------------------------------
const RECENT_PAGE_SIZE = 50

export function useRecentInfinite(params: Omit<RecentParams, 'limit' | 'offset'> = {}) {
  return useInfiniteQuery({
    queryKey: ['recentInfinite', params] as const,
    queryFn: async ({ pageParam }) => {
      const { data, error } = await apiClient.GET('/api/recent', {
        params: { query: { ...params, limit: RECENT_PAGE_SIZE, offset: pageParam as number } },
      })
      return assertOk(data, error)
    },
    initialPageParam: 0,
    getNextPageParam: (_lastPage, allPages) => {
      const loaded = allPages.reduce((sum, p) => sum + p.items.length, 0)
      const total = allPages[0]?.total ?? 0
      return loaded < total ? loaded : undefined
    },
    staleTime: 30_000,
  })
}

// ---------------------------------------------------------------------------
// GET /api/sessions  (history table, with all filters)
// ---------------------------------------------------------------------------
export function useSessions(params: SessionsParams = {}) {
  return useQuery({
    queryKey: QK.sessions(params),
    queryFn: async () => {
      const { data, error } = await apiClient.GET('/api/sessions', {
        params: { query: params },
      })
      return assertOk(data, error)
    },
    staleTime: 30_000,
  })
}

// ---------------------------------------------------------------------------
// GET /api/in-progress  — polled every 30 s while page is open
// ---------------------------------------------------------------------------
export function useInProgress() {
  return useQuery({
    queryKey: QK.inProgress,
    queryFn: async () => {
      const { data, error } = await apiClient.GET('/api/in-progress')
      return assertOk(data, error)
    },
    staleTime: 30_000,
    refetchInterval: 30_000,
  })
}

// ---------------------------------------------------------------------------
// GET /api/shows
// ---------------------------------------------------------------------------
export interface ShowsParams {
  search?: string
  filter?: string
  sort?: string
}

export function useShows(params: ShowsParams = {}) {
  return useQuery({
    queryKey: QK.shows(params),
    queryFn: async () => {
      const { data, error } = await apiClient.GET('/api/shows', {
        params: { query: params },
      })
      return assertOk(data, error)
    },
    staleTime: 60_000,
  })
}

// ---------------------------------------------------------------------------
// GET /api/shows/{show_id}
// ---------------------------------------------------------------------------
export function useShowDetail(showId: number) {
  return useQuery({
    queryKey: QK.showDetail(showId),
    queryFn: async () => {
      const { data, error } = await apiClient.GET('/api/shows/{show_id}', {
        params: { path: { show_id: showId } },
      })
      return assertOk(data, error)
    },
    staleTime: 60_000,
    enabled: showId > 0,
  })
}

// ---------------------------------------------------------------------------
// GET /api/shows/{show_id}/seasons/{season}
// ---------------------------------------------------------------------------
export function useSeasonDetail(showId: number, season: number) {
  return useQuery({
    queryKey: QK.seasonDetail(showId, season),
    queryFn: async () => {
      const { data, error } = await apiClient.GET('/api/shows/{show_id}/seasons/{season}', {
        params: { path: { show_id: showId, season } },
      })
      return assertOk(data, error)
    },
    staleTime: 60_000,
    enabled: showId > 0,
  })
}

// ---------------------------------------------------------------------------
// GET /api/movies
// ---------------------------------------------------------------------------
export interface MovieParams {
  search?: string | null
  filter?: string
  sort?: string
  limit?: number
  offset?: number
}

export interface RecentlyAddedParams {
  limit?: number
  offset?: number
  type?: string | null
}

export function useMovies(params: MovieParams = {}) {
  return useQuery({
    queryKey: QK.movies(params),
    queryFn: async () => {
      const { data, error } = await apiClient.GET('/api/movies', {
        params: { query: params },
      })
      return assertOk(data, error)
    },
    staleTime: 60_000,
  })
}

// ---------------------------------------------------------------------------
// GET /api/recently-added
// ---------------------------------------------------------------------------
export function useRecentlyAdded(params: RecentlyAddedParams = {}) {
  return useQuery({
    queryKey: QK.recentlyAdded(params),
    queryFn: async () => {
      const { data, error } = await apiClient.GET('/api/recently-added', {
        params: { query: params },
      })
      return assertOk(data, error)
    },
    staleTime: 60_000,
  })
}

// ---------------------------------------------------------------------------
// GET /api/items/{item_id}
// ---------------------------------------------------------------------------
export function useItem(id: number) {
  return useQuery({
    queryKey: QK.item(id),
    queryFn: async () => {
      const { data, error } = await apiClient.GET('/api/items/{item_id}', {
        params: { path: { item_id: id } },
      })
      return assertOk(data, error)
    },
    staleTime: 60_000,
    enabled: id > 0,
  })
}

// ---------------------------------------------------------------------------
// GET /api/stats
// ---------------------------------------------------------------------------
export function useStats(days = 30) {
  return useQuery({
    queryKey: QK.stats(days),
    queryFn: async () => {
      const { data, error } = await apiClient.GET('/api/stats', {
        params: { query: { days } },
      })
      return assertOk(data, error)
    },
    staleTime: 60_000,
  })
}

// ---------------------------------------------------------------------------
// GET /api/admin/artwork-status  — polled every 10 s during download
// ---------------------------------------------------------------------------
export function useArtworkStatus() {
  return useQuery({
    queryKey: QK.artworkStatus,
    queryFn: async () => {
      const { data, error } = await apiClient.GET('/api/admin/artwork-status')
      return assertOk(data, error)
    },
    staleTime: 10_000,
    refetchInterval: 10_000,
  })
}

// ---------------------------------------------------------------------------
// GET /api/admin/cast-status  — polled every 10 s during enrichment
// ---------------------------------------------------------------------------
export function useCastStatus() {
  return useQuery({
    queryKey: QK.castStatus,
    queryFn: async () => {
      const { data, error } = await apiClient.GET('/api/admin/cast-status')
      return assertOk(data, error)
    },
    staleTime: 10_000,
    refetchInterval: 10_000,
  })
}

// ---------------------------------------------------------------------------
// GET /api/admin/settings  +  PUT /api/admin/settings
// ---------------------------------------------------------------------------
export interface AdminSettings {
  min_started_seconds: number
  session_gap_hours: number
  watched_percent: number
  watched_remaining_minutes_movie: number
  watched_remaining_minutes_episode: number
  poll_seconds: number
  library_sync_hours: number
}

export function useAdminSettings() {
  return useQuery({
    queryKey: ['adminSettings'] as const,
    queryFn: async () => {
      const { data, error } = await apiClient.GET('/api/admin/settings' as never)
      return assertOk(data as unknown as AdminSettings, error)
    },
    staleTime: 30_000,
  })
}

export function useUpdateSettings() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: async (updates: Partial<AdminSettings>) => {
      const { data, error } = await apiClient.PUT('/api/admin/settings' as never, {
        body: updates,
      } as never)
      return assertOk(data as unknown as AdminSettings, error)
    },
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['adminSettings'] })
      queryClient.invalidateQueries({ queryKey: ['health'] })
    },
  })
}

// ---------------------------------------------------------------------------
// POST /api/admin/rebuild-sessions  (mutation — invalidates everything)
// ---------------------------------------------------------------------------
export function useRebuildSessions() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: async () => {
      const { data, error } = await apiClient.POST('/api/admin/rebuild-sessions')
      return assertOk(data, error)
    },
    onSuccess: () => {
      // Rebuild affects sessions, recent, stats, shows — invalidate all
      queryClient.invalidateQueries()
    },
  })
}

// ---------------------------------------------------------------------------
// GET /api/admin/jobs  — polled while any job is running
// POST /api/admin/poll, /sync-library, /fetch-artwork, /enrich-metadata
// ---------------------------------------------------------------------------
export interface JobState {
  name: string
  running: boolean
  last_run?: string | null
  last_result?: string | null
}

export function useJobs() {
  return useQuery({
    queryKey: ['jobs'] as const,
    queryFn: async () => {
      const { data, error } = await apiClient.GET('/api/admin/jobs' as never)
      return assertOk(data as unknown as JobState[], error)
    },
    staleTime: 2_000,
    refetchInterval: (query) => {
      const jobs = query.state.data as JobState[] | undefined
      return jobs?.some(j => j.running) ? 5_000 : false
    },
  })
}

// ---------------------------------------------------------------------------
// DELETE /api/sessions/{session_id}  — soft-delete (hide) a watch session
// ---------------------------------------------------------------------------
export function useHideSession() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: async (sessionId: number) => {
      const { error } = await apiClient.DELETE('/api/sessions/{session_id}' as never, {
        params: { path: { session_id: sessionId } },
      } as never)
      if (error) throw new Error(String(error))
    },
    onSuccess: () => {
      // Invalidate item queries so the detail page refreshes
      queryClient.invalidateQueries({ queryKey: ['item'] })
      queryClient.invalidateQueries({ queryKey: QK.inProgress })
      queryClient.invalidateQueries({ queryKey: ['recentInfinite'] })
    },
  })
}

/** Trigger one of the fire-and-forget admin jobs by backend name. */
export function useTriggerJob(jobName: string) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: async () => {
      const endpoint = `/api/admin/${jobName.replace(/_/g, '-')}` as never
      const { data, error } = await apiClient.POST(endpoint)
      return assertOk(data, error)
    },
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['jobs'] })
    },
  })
}

// ---------------------------------------------------------------------------
// GET /api/search
// ---------------------------------------------------------------------------
export interface SearchParams {
  q: string
  type?: string
  limit?: number
}

export function useSearch(params: SearchParams, enabled = true) {
  return useQuery({
    queryKey: ['search', params] as const,
    queryFn: async () => {
      const { data, error } = await apiClient.GET('/api/search', {
        params: { query: { q: params.q, type: params.type, limit: params.limit } },
      })
      return assertOk(data, error)
    },
    enabled: enabled && params.q.trim().length > 0,
    staleTime: 60_000,
  })
}

// ---------------------------------------------------------------------------
// GET /api/tmdb/movie/{tmdb_id}
// ---------------------------------------------------------------------------
export function useTMDBMovie(tmdbId: number | null) {
  return useQuery({
    queryKey: ['tmdbMovie', tmdbId] as const,
    queryFn: async () => {
      const { data, error } = await apiClient.GET('/api/tmdb/movie/{tmdb_id}', {
        params: { path: { tmdb_id: tmdbId! } },
      })
      return assertOk(data, error)
    },
    enabled: tmdbId !== null,
    staleTime: 24 * 60 * 60_000, // 24 h (backend caches for 30 days)
  })
}

// ---------------------------------------------------------------------------
// GET /api/tmdb/tv/{tmdb_id}
// ---------------------------------------------------------------------------
export function useTMDBTV(tmdbId: number | null) {
  return useQuery({
    queryKey: ['tmdbTV', tmdbId] as const,
    queryFn: async () => {
      const { data, error } = await apiClient.GET('/api/tmdb/tv/{tmdb_id}', {
        params: { path: { tmdb_id: tmdbId! } },
      })
      return assertOk(data, error)
    },
    enabled: tmdbId !== null,
    staleTime: 24 * 60 * 60_000,
  })
}

// ---------------------------------------------------------------------------
// GET /api/tmdb/tv/{tmdb_id}/season/{season_number}
// ---------------------------------------------------------------------------
export function useTMDBSeason(tmdbId: number | null, season: number | null) {
  return useQuery({
    queryKey: ['tmdbSeason', tmdbId, season] as const,
    queryFn: async () => {
      const { data, error } = await apiClient.GET(
        '/api/tmdb/tv/{tmdb_id}/season/{season_number}',
        { params: { path: { tmdb_id: tmdbId!, season_number: season! } } },
      )
      return assertOk(data, error)
    },
    enabled: tmdbId !== null && season !== null,
    staleTime: 24 * 60 * 60_000,
  })
}

// ---------------------------------------------------------------------------
// GET /api/recently-viewed
// ---------------------------------------------------------------------------
export function useRecentlyViewed(limit = 20) {
  return useQuery({
    queryKey: ['recentlyViewed', limit] as const,
    queryFn: async () => {
      const { data, error } = await apiClient.GET('/api/recently-viewed', {
        params: { query: { limit } },
      })
      return assertOk(data, error)
    },
    staleTime: 30_000,
  })
}

// ---------------------------------------------------------------------------
// POST /api/watched  — manual watch history
// ---------------------------------------------------------------------------
export interface WatchedItemIn {
  media_type: string
  tmdb_id: number
  season?: number | null
  episode?: number | null
  watched_at: string
}

export function usePostWatched() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: async (items: WatchedItemIn[]) => {
      const { data, error } = await apiClient.POST('/api/watched', {
        body: { items },
      })
      return assertOk(data, error)
    },
    onSuccess: () => {
      // Invalidate history views
      queryClient.invalidateQueries({ queryKey: QK.recent({}) })
      queryClient.invalidateQueries({ queryKey: ['recentInfinite'] })
      queryClient.invalidateQueries({ queryKey: ['recentlyViewed'] })
      queryClient.invalidateQueries({ queryKey: QK.inProgress })
    },
  })
}

// ---------------------------------------------------------------------------
// GET /api/actors/{tmdb_person_id}
// ---------------------------------------------------------------------------
export function useActor(tmdbPersonId: number | null) {
  return useQuery({
    queryKey: QK.actor(tmdbPersonId!),
    queryFn: async () => {
      const { data, error } = await apiClient.GET(
        '/api/actors/{tmdb_person_id}' as never,
        { params: { path: { tmdb_person_id: tmdbPersonId! } } } as never,
      )
      return assertOk(data as unknown as import('./types').components['schemas']['ActorDetailOut'], error)
    },
    enabled: tmdbPersonId !== null,
    staleTime: 60 * 60_000,  // 1 hour (biography changes rarely)
  })
}

// ---------------------------------------------------------------------------
// GET /api/actors/{tmdb_person_id}/recommendations
// ---------------------------------------------------------------------------
export interface ActorDiscoveryItem {
  tmdb_id: number
  media_type: string
  title: string
  poster_url: string | null
  year: number | null
  popularity: number | null
  in_library: boolean
  watched: boolean
}

export interface ActorRecommendationsData {
  most_popular: ActorDiscoveryItem[]
  most_recent: ActorDiscoveryItem[]
}

export function useActorRecommendations(tmdbPersonId: number | null) {
  return useQuery({
    queryKey: ['actorRecommendations', tmdbPersonId] as const,
    queryFn: async () => {
      const { data, error } = await apiClient.GET(
        '/api/actors/{tmdb_person_id}/recommendations' as never,
        { params: { path: { tmdb_person_id: tmdbPersonId! } } } as never,
      )
      return assertOk(data as unknown as ActorRecommendationsData, error)
    },
    enabled: tmdbPersonId !== null,
    staleTime: 24 * 60 * 60_000,  // 24 h (cached 30 days server-side)
  })
}

// ---------------------------------------------------------------------------
// GET /api/actors/{tmdb_person_id}/filmography
// ---------------------------------------------------------------------------
export type CreditType = 'acting' | 'self' | 'production' | 'unknown'

export interface FilmographyItemData {
  tmdb_id: number
  media_type: string
  title: string
  year: number | null
  poster_url: string | null
  character: string | null
  job: string | null
  credit_type: CreditType
  item_id: number | null
  show_id: number | null
  in_library: boolean
  watched: boolean
  watched_episodes: number | null
  total_episodes: number | null
}

export interface ActorFilmographyData {
  movies: FilmographyItemData[]
  tv_shows: FilmographyItemData[]
}

export function useActorFilmography(tmdbPersonId: number | null) {
  return useQuery({
    queryKey: ['actorFilmography', tmdbPersonId] as const,
    queryFn: async () => {
      const { data, error } = await apiClient.GET(
        '/api/actors/{tmdb_person_id}/filmography' as never,
        { params: { path: { tmdb_person_id: tmdbPersonId! } } } as never,
      )
      return assertOk(data as unknown as ActorFilmographyData, error)
    },
    enabled: tmdbPersonId !== null,
    staleTime: 24 * 60 * 60_000,  // 24 h (TMDB combined_credits cached 30 days server-side)
  })
}

// ---------------------------------------------------------------------------
// GET /api/actors/{tmdb_person_id}/recently-played
// ---------------------------------------------------------------------------
export interface ActorRecentSessionData {
  session_id: number
  media_type: string
  title: string
  show_title: string | null
  season_number: number | null
  episode_number: number | null
  completed_at: string | null
  item_id: number | null
  show_id: number | null
  poster_url: string | null
}

export function useActorRecentSessions(tmdbPersonId: number | null) {
  return useQuery({
    queryKey: ['actorRecentSessions', tmdbPersonId] as const,
    queryFn: async () => {
      const { data, error } = await apiClient.GET(
        '/api/actors/{tmdb_person_id}/recently-played' as never,
        { params: { path: { tmdb_person_id: tmdbPersonId! } } } as never,
      )
      return assertOk(data as unknown as ActorRecentSessionData[], error)
    },
    enabled: tmdbPersonId !== null,
    staleTime: 5 * 60_000,  // 5 min (watch history changes frequently)
  })
}

// ---------------------------------------------------------------------------
// GET /api/dashboard/stats
// ---------------------------------------------------------------------------
export function useDashboardStats() {
  return useQuery({
    queryKey: ['dashboardStats'] as const,
    queryFn: async () => {
      const { data, error } = await apiClient.GET('/api/dashboard/stats' as never)
      return assertOk(
        data as unknown as import('./types').components['schemas']['DashboardStatsOut'],
        error,
      )
    },
    staleTime: 5 * 60_000,
  })
}

// ---------------------------------------------------------------------------
// Configuration API types (not in auto-generated types.ts)
// ---------------------------------------------------------------------------
export interface ConfigKodiData {
  host: string; port: number; user: string; password_is_set: boolean; db_name: string
}
export interface ConfigJSONRPCData {
  url: string; user: string; password_is_set: boolean
}
export interface ConfigTMDBData {
  api_key_is_set: boolean
}
export interface ConfigMQTTData {
  host: string; port: number; user: string; password_is_set: boolean; discovery_prefix: string
}
export interface ConfigAppData {
  public_base_url: string; log_level: string; tz: string
}
export interface ConfigAllData {
  kodi: ConfigKodiData; jsonrpc: ConfigJSONRPCData; tmdb: ConfigTMDBData
  mqtt: ConfigMQTTData; app: ConfigAppData
}
export interface ConnectionTestResult {
  status: 'ok' | 'error' | 'not_configured'
  message: string
}

// ---------------------------------------------------------------------------
// GET /api/admin/config
// ---------------------------------------------------------------------------
export function useAdminConfig() {
  return useQuery({
    queryKey: ['adminConfig'] as const,
    queryFn: async () => {
      const { data, error } = await apiClient.GET('/api/admin/config' as never)
      return assertOk(data as unknown as ConfigAllData, error)
    },
    staleTime: 60_000,
  })
}

// ---------------------------------------------------------------------------
// PUT /api/admin/config/* — config section mutations
// ---------------------------------------------------------------------------
export function useUpdateConfigKodi() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: async (body: { host: string; port: number; user: string; password?: string | null; db_name: string }) => {
      const { data, error } = await apiClient.PUT('/api/admin/config/kodi' as never, { body } as never)
      return assertOk(data as unknown as ConnectionTestResult, error)
    },
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ['adminConfig'] }),
  })
}

export function useUpdateConfigJSONRPC() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: async (body: { url: string; user: string; password?: string | null }) => {
      const { data, error } = await apiClient.PUT('/api/admin/config/jsonrpc' as never, { body } as never)
      return assertOk(data as unknown as ConnectionTestResult, error)
    },
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ['adminConfig'] }),
  })
}

export function useUpdateConfigTMDB() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: async (body: { api_key?: string | null }) => {
      const { data, error } = await apiClient.PUT('/api/admin/config/tmdb' as never, { body } as never)
      return assertOk(data as unknown as ConnectionTestResult, error)
    },
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ['adminConfig'] }),
  })
}

export function useUpdateConfigMQTT() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: async (body: { host: string; port: number; user: string; password?: string | null; discovery_prefix: string }) => {
      const { data, error } = await apiClient.PUT('/api/admin/config/mqtt' as never, { body } as never)
      return assertOk(data as unknown as ConnectionTestResult, error)
    },
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ['adminConfig'] }),
  })
}

export function useUpdateConfigApp() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: async (body: { public_base_url: string; log_level: string; tz: string }) => {
      const { data, error } = await apiClient.PUT('/api/admin/config/app' as never, { body } as never)
      return assertOk(data as unknown as ConnectionTestResult, error)
    },
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ['adminConfig'] }),
  })
}

// ---------------------------------------------------------------------------
// Backup / Restore / Verify types
// ---------------------------------------------------------------------------
export interface BackupInfoOut {
  filename: string
  size_bytes: number
  created_at: string
  sessions?: number | null
  media_items?: number | null
  shows?: number | null
  schema_version?: string | null
}

export interface BackupListOut {
  backups: BackupInfoOut[]
  backup_dir: string
}

export interface VerifyResultOut {
  ok: boolean
  error?: string | null
  schema_version?: string | null
  app_compatible: boolean
  sessions?: number | null
  media_items?: number | null
  shows?: number | null
  created_at?: string | null
  credentials_stripped: boolean
}

export interface RestoreResultOut {
  success: boolean
  message: string
}

/** A backup to operate on: either a server-side filename or a user-uploaded File. */
export type BackupTarget = { file: File } | { filename: string }

// ---------------------------------------------------------------------------
// Trakt import types
// ---------------------------------------------------------------------------
export interface TraktDryRunOut {
  upload_id: string
  username: string
  plays_raw_count: number
  plays_deduplicated_count: number
  plays_bulk_flagged_count: number
  items_matched: number
  items_unmatched: number
  sessions_skip: number
  sessions_merge: number
  sessions_replace_placeholder: number
  sessions_new_session: number
  movie_ratings_count: number
  episode_ratings_count: number
  show_ratings_count: number
}

// ---------------------------------------------------------------------------
// Artwork missing / recovery types
// ---------------------------------------------------------------------------
export interface ArtworkMissingOut {
  total_missing: number
  by_type: Record<string, number>  // e.g. { poster: 42, fanart: 7, thumb: 15 }
}

// ---------------------------------------------------------------------------
// GET /api/admin/backup  — list server-side backups
// ---------------------------------------------------------------------------
export function useBackupList() {
  return useQuery({
    queryKey: QK.backupList,
    queryFn: async (): Promise<BackupListOut> => {
      const response = await fetch('/api/admin/backup')
      if (!response.ok) throw new Error(`HTTP ${response.status}`)
      return response.json()
    },
    staleTime: 30_000,
  })
}

// ---------------------------------------------------------------------------
// POST /api/admin/backup  — create a new server-side backup
// ---------------------------------------------------------------------------
export function useCreateBackup() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: async (): Promise<BackupInfoOut> => {
      const response = await fetch('/api/admin/backup', { method: 'POST' })
      if (!response.ok) {
        const text = await response.text()
        throw new Error(text || `HTTP ${response.status}`)
      }
      return response.json()
    },
    onSuccess: () => queryClient.invalidateQueries({ queryKey: QK.backupList }),
  })
}

// ---------------------------------------------------------------------------
// POST /api/admin/backup/verify  — verify integrity + schema compatibility
// Accepts either a File upload or a server-side filename.
// ---------------------------------------------------------------------------
export function useVerifyBackup() {
  return useMutation({
    mutationFn: async (target: BackupTarget): Promise<VerifyResultOut> => {
      let response: Response
      if ('file' in target) {
        const fd = new FormData()
        fd.append('file', target.file)
        response = await fetch('/api/admin/backup/verify', { method: 'POST', body: fd })
      } else {
        const url = `/api/admin/backup/verify?filename=${encodeURIComponent(target.filename)}`
        response = await fetch(url, { method: 'POST' })
      }
      if (!response.ok) {
        const text = await response.text()
        throw new Error(text || `HTTP ${response.status}`)
      }
      return response.json()
    },
  })
}

// ---------------------------------------------------------------------------
// POST /api/admin/backup/restore  — restore the database from a backup
// Accepts either a File upload or a server-side filename.
// ---------------------------------------------------------------------------
export function useRestoreBackup() {
  return useMutation({
    mutationFn: async (target: BackupTarget): Promise<RestoreResultOut> => {
      let response: Response
      if ('file' in target) {
        const fd = new FormData()
        fd.append('file', target.file)
        response = await fetch('/api/admin/backup/restore', { method: 'POST', body: fd })
      } else {
        const url = `/api/admin/backup/restore?filename=${encodeURIComponent(target.filename)}`
        response = await fetch(url, { method: 'POST' })
      }
      if (!response.ok) {
        const text = await response.text()
        throw new Error(text || `HTTP ${response.status}`)
      }
      return response.json()
    },
  })
}

// ---------------------------------------------------------------------------
// DELETE /api/admin/backup/{filename}
// ---------------------------------------------------------------------------
export function useDeleteBackup() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: async (filename: string): Promise<void> => {
      const response = await fetch(`/api/admin/backup/${encodeURIComponent(filename)}`, {
        method: 'DELETE',
      })
      if (!response.ok) {
        const text = await response.text()
        throw new Error(text || `HTTP ${response.status}`)
      }
    },
    onSuccess: () => queryClient.invalidateQueries({ queryKey: QK.backupList }),
  })
}

// ---------------------------------------------------------------------------
// POST /api/admin/artwork/recover-missing  — reset stuck budgets + fill
// ---------------------------------------------------------------------------
export function useRecoverMissingArtwork() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: async (): Promise<void> => {
      const response = await fetch('/api/admin/artwork/recover-missing', { method: 'POST' })
      if (!response.ok) {
        const text = await response.text()
        throw new Error(text || `HTTP ${response.status}`)
      }
    },
    onSuccess: () => queryClient.invalidateQueries({ queryKey: QK.artworkMissing }),
  })
}

// ---------------------------------------------------------------------------
// GET /api/admin/artwork/missing  — count items missing required art types
// ---------------------------------------------------------------------------
export function useArtworkMissing() {
  return useQuery({
    queryKey: QK.artworkMissing,
    queryFn: async (): Promise<ArtworkMissingOut> => {
      const response = await fetch('/api/admin/artwork/missing')
      if (!response.ok) throw new Error(`HTTP ${response.status}`)
      return response.json()
    },
    staleTime: 60_000,
  })
}

// ---------------------------------------------------------------------------
// POST /api/items/{id}/recover-artwork  — single-item targeted recovery
// ---------------------------------------------------------------------------
export function useRecoverItemArtwork(itemId: number) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: async (): Promise<void> => {
      const response = await fetch(`/api/items/${itemId}/recover-artwork`, { method: 'POST' })
      if (!response.ok) {
        const text = await response.text()
        throw new Error(text || `HTTP ${response.status}`)
      }
    },
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: QK.item(itemId) })
      queryClient.invalidateQueries({ queryKey: QK.artworkMissing })
    },
  })
}

// ---------------------------------------------------------------------------
// POST /api/shows/{show_id}/refresh-cast  — force-refresh show + episode cast
// ---------------------------------------------------------------------------
export function useRefreshShowCast(showId: number) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: async (): Promise<void> => {
      const response = await fetch(`/api/shows/${showId}/refresh-cast`, { method: 'POST' })
      if (!response.ok) {
        const text = await response.text()
        throw new Error(text || `HTTP ${response.status}`)
      }
    },
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: QK.showDetail(showId) })
    },
  })
}

// ---------------------------------------------------------------------------
// POST /api/admin/trakt/analyze  — parse Trakt export ZIP, return dry-run summary
// ---------------------------------------------------------------------------
export function useTraktAnalyze() {
  return useMutation({
    mutationFn: async (file: File): Promise<TraktDryRunOut> => {
      const fd = new FormData()
      fd.append('file', file)
      const response = await fetch('/api/admin/trakt/analyze', { method: 'POST', body: fd })
      if (!response.ok) {
        const text = await response.text()
        throw new Error(text || `HTTP ${response.status}`)
      }
      return response.json()
    },
  })
}

// ---------------------------------------------------------------------------
// Trakt import batch types
// ---------------------------------------------------------------------------
export interface TraktImportStartOut {
  batch_id: number
  message: string
}

export interface TraktBatchOut {
  id: number
  upload_id: string
  /** "pending" | "running" | "done" | "failed" | "undone" */
  status: string
  started_at: string
  finished_at: string | null
  error: string | null
  backup_filename: string | null
  sessions_skip: number
  sessions_merge: number
  sessions_replace_placeholder: number
  sessions_new_session: number
  items_created: number
}

// ---------------------------------------------------------------------------
// POST /api/admin/trakt/import/{upload_id}  — start import job
// ---------------------------------------------------------------------------
export function useTraktImport() {
  return useMutation({
    mutationFn: async (uploadId: string): Promise<TraktImportStartOut> => {
      const r = await fetch(`/api/admin/trakt/import/${uploadId}`, { method: 'POST' })
      if (!r.ok) {
        const text = await r.text()
        throw new Error(text || `HTTP ${r.status}`)
      }
      return r.json()
    },
  })
}

// ---------------------------------------------------------------------------
// GET /api/admin/trakt/batches/{batch_id}  — poll a single batch
// ---------------------------------------------------------------------------
export function useTraktBatch(batchId: number | null, enabled: boolean) {
  return useQuery({
    queryKey: ['traktBatch', batchId],
    queryFn: async (): Promise<TraktBatchOut> => {
      const r = await fetch(`/api/admin/trakt/batches/${batchId}`)
      if (!r.ok) throw new Error(`HTTP ${r.status}`)
      return r.json()
    },
    enabled: enabled && batchId !== null,
    refetchInterval: (query) => {
      const s = query.state.data?.status
      return s === 'running' || s === 'pending' ? 1000 : false
    },
  })
}

// ---------------------------------------------------------------------------
// GET /api/admin/trakt/batches  — list all batches (batch history)
// ---------------------------------------------------------------------------
export function useTraktBatches() {
  return useQuery({
    queryKey: ['traktBatches'],
    queryFn: async (): Promise<TraktBatchOut[]> => {
      const r = await fetch('/api/admin/trakt/batches')
      if (!r.ok) throw new Error(`HTTP ${r.status}`)
      return r.json()
    },
    staleTime: 10_000,
  })
}

// ---------------------------------------------------------------------------
// POST /api/admin/trakt/batches/{batch_id}/undo  — undo an import batch
// ---------------------------------------------------------------------------
export function useTraktUndo() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: async (batchId: number) => {
      const r = await fetch(`/api/admin/trakt/batches/${batchId}/undo`, { method: 'POST' })
      if (!r.ok) {
        const text = await r.text()
        throw new Error(text || `HTTP ${r.status}`)
      }
      return r.json()
    },
    onSuccess: (_data, batchId) => {
      queryClient.invalidateQueries({ queryKey: ['traktBatches'] })
      queryClient.invalidateQueries({ queryKey: ['traktBatch', batchId] })
    },
  })
}

// ---------------------------------------------------------------------------
// POST /api/items/{item_id}/refresh-cast  — force-refresh item cast
// ---------------------------------------------------------------------------
export function useRefreshItemCast(itemId: number) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: async (): Promise<void> => {
      const response = await fetch(`/api/items/${itemId}/refresh-cast`, { method: 'POST' })
      if (!response.ok) {
        const text = await response.text()
        throw new Error(text || `HTTP ${response.status}`)
      }
    },
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: QK.item(itemId) })
    },
  })
}
