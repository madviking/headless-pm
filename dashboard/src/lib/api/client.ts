import axios, { AxiosInstance } from 'axios';
import { 
  Agent, Epic, Feature, Task, TaskComment, Document, 
  Mention, Service, ProjectContext, Changes,
  TaskStatus, AgentRole, SkillLevel, DocumentType
} from '@/lib/types';

let legacyCredential = '';
let localLegacyReads = false;

export class LegacyRequestError extends Error {
  constructor(public readonly status: number | undefined, message: string) {
    super(message);
  }
}

interface LegacyServiceObservation {
  id: number;
  service_name: string;
  status: 'up' | 'down' | 'starting';
  last_heartbeat: string | null;
  last_ping_at: string | null;
}

export function setLegacyCredential(credential: string) {
  legacyCredential = credential;
}

async function readLocalLegacy<T>(path: string, signal?: AbortSignal): Promise<T> {
  const [resource, search] = path.split('?', 2);
  const query = new URLSearchParams(search);
  query.set('resource', resource);
  try {
    const response = await fetch('/api/legacy/read?' + query, {
      headers: { 'X-Headless-PM-Local-Read': '1' },
      mode: 'same-origin',
      credentials: 'omit',
      cache: 'no-store',
      redirect: 'error',
      signal,
    });
    if (!response.ok) throw new LegacyRequestError(response.status, 'Local dashboard read failed.');
    return await response.json() as T;
  } catch (error) {
    if (error instanceof LegacyRequestError) throw error;
    throw new LegacyRequestError(undefined, 'Local dashboard read failed.');
  }
}

export async function connectLocalLegacyReads(signal: AbortSignal) {
  const tasks = await readLocalLegacy<Task[]>('/tasks', signal);
  if (!Array.isArray(tasks)) throw new LegacyRequestError(undefined, 'Invalid local tasks response.');
  if (!signal.aborted) localLegacyReads = true;
}

export class HeadlessPMClient {
  private client: AxiosInstance;

  constructor(baseURL = process.env.NEXT_PUBLIC_API_URL || 'http://localhost:6969', private readonly apiKey?: string) {
    this.client = axios.create({ baseURL: `${baseURL}/api/v1` });
    this.client.interceptors.request.use((config) => {
      const credential = apiKey ?? legacyCredential;
      if (credential) config.headers.set('X-API-Key', credential);
      if (!credential && localLegacyReads) {
        throw new LegacyRequestError(403, 'Enter a v1 API key to make changes.');
      }
      return config;
    });
    this.client.interceptors.response.use(undefined, (failure: unknown) => {
      if (failure instanceof LegacyRequestError) throw failure;
      // Axios errors retain the request configuration, including credentials.
      if (axios.isAxiosError(failure)) {
        const status = failure.response?.status;
        const detail = failure.response?.data?.detail;
        throw new LegacyRequestError(status, typeof detail === 'string' ? detail : 'Legacy API request failed.');
      }
      throw new LegacyRequestError(undefined, 'Legacy API request failed.');
    });
  }

  private async get<T>(path: string): Promise<T> {
    if (localLegacyReads && this.apiKey === undefined && !legacyCredential) {
      return readLocalLegacy<T>(path);
    }
    const { data } = await this.client.get<T>(path);
    return data;
  }

  // Agent endpoints
  async registerAgent(agentId: string, role: AgentRole, skillLevel: SkillLevel, name?: string) {
    const { data } = await this.client.post<Agent>('/register', {
      agent_id: agentId,
      role,
      skill_level: skillLevel,
      name
    });
    return data;
  }

  async getAgents() {
    return this.get<Agent[]>('/agents');
  }

  async deleteAgent(agentId: string) {
    await this.client.delete(`/agents/${agentId}`);
  }

  // Epic endpoints
  async getEpics() {
    return this.get<Epic[]>('/epics');
  }

  async createEpic(name: string, description?: string, pmId?: string) {
    const { data } = await this.client.post<Epic>('/epics', {
      name,
      description,
      pm_id: pmId
    });
    return data;
  }

  async deleteEpic(id: number) {
    await this.client.delete(`/epics/${id}`);
  }

  // Feature endpoints
  async getFeatures(epicId?: number) {
    const url = epicId ? `/features/${epicId}` : '/features';
    return this.get<Feature[]>(url);
  }

  async createFeature(epicId: number, name: string, description?: string) {
    const { data } = await this.client.post<Feature>('/features', {
      epic_id: epicId,
      name,
      description
    });
    return data;
  }

  // Task endpoints
  async getTasks() {
    return this.get<Task[]>('/tasks');
  }

  async getTasksByFeature(featureId: number) {
    return this.get<Task[]>(`/tasks/feature/${featureId}`);
  }

  async createTask(task: {
    feature_id: number;
    title: string;
    description?: string;
    assigned_role?: AgentRole;
    difficulty: string;
    complexity: string;
  }) {
    const { data } = await this.client.post<Task>('/tasks/create', task);
    return data;
  }

  async updateTaskStatus(taskId: number, status: TaskStatus, agentId: string) {
    const url = `/tasks/${taskId}/status?agent_id=${encodeURIComponent(agentId)}`;
    const { data } = await this.client.put<Task>(url, { status });
    return data;
  }

  async addTaskComment(taskId: number, agentId: string, content: string) {
    const { data } = await this.client.post<TaskComment>(`/tasks/${taskId}/comment`, {
      agent_id: agentId,
      content
    });
    return data;
  }

  // Document endpoints
  async getDocuments(authorId?: string, type?: DocumentType) {
    const params = new URLSearchParams();
    if (authorId) params.append('author_id', authorId);
    if (type) params.append('type', type);
    
    return this.get<Document[]>(`/documents?${params.toString()}`);
  }

  async getDocument(documentId: number) {
    return this.get<Document>(`/documents/${documentId}`);
  }

  async createDocument(document: {
    type: DocumentType;
    title: string;
    content: string;
    author_id: string;
  }) {
    const { data } = await this.client.post<Document>('/documents', document);
    return data;
  }

  // Mention endpoints
  async getMentions(agentId?: string, unreadOnly = false) {
    const params = new URLSearchParams();
    if (agentId) {
      params.append('agent_id', agentId);
    }
    // Always explicitly set unread_only parameter
    params.append('unread_only', unreadOnly ? 'true' : 'false');
    
    console.log('Fetching mentions with params:', params.toString());
    const data = await this.get<Mention[]>(`/mentions?${params.toString()}`);
    console.log('Mentions response:', data);
    return data;
  }

  async getMentionsByRole(role?: string, unreadOnly = false) {
    const params = new URLSearchParams();
    if (role) {
      params.append('role', role);
    }
    params.append('unread_only', unreadOnly ? 'true' : 'false');
    
    console.log('Fetching mentions by role with params:', params.toString());
    const data = await this.get<Mention[]>(`/mentions/by-role?${params.toString()}`);
    console.log('Mentions by role response:', data);
    return data;
  }

  async markMentionRead(mentionId: number) {
    await this.client.put(`/mentions/${mentionId}/read`);
  }

  // Service endpoints
  async getServices() {
    return this.get<Service[]>('/services');
  }

  getServiceObservations() {
    return this.get<LegacyServiceObservation[]>('/services');
  }

  async registerService(service: {
    name: string;
    type: string;
    endpoint_url: string;
    ping_url?: string;
    metadata?: Record<string, any>;
  }) {
    const { data } = await this.client.post<Service>('/services/register', service);
    return data;
  }

  async sendHeartbeat(serviceName: string) {
    await this.client.post(`/services/${serviceName}/heartbeat`);
  }

  // Context and changes
  async getContext() {
    return this.get<ProjectContext>('/context');
  }

  async getChanges(since: number, agentId?: string) {
    const params = new URLSearchParams();
    params.append('since', since.toString());
    if (agentId) params.append('agent_id', agentId);
    
    return this.get<Changes>(`/changes?${params.toString()}`);
  }

  async getChangelog(hours = 24) {
    return this.get(`/changelog?hours=${hours}`);
  }
}
