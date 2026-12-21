export type InputComponentType =
  | 'textbox'
  | 'number'
  | 'slider'
  | 'dropdown'
  | 'checkbox'
  | 'radio'
  | 'file_upload'
  | 'image_upload'
  | 'audio_upload'
  | 'date_picker';

export type OutputComponentType =
  | 'text'
  | 'number'
  | 'image'
  | 'audio'
  | 'json'
  | 'dataframe'
  | 'label'
  | 'plot';

export interface ComponentConfig {
  id: string;
  type: InputComponentType | OutputComponentType;
  label: string;
  placeholder?: string;
  info?: string;
  defaultValue?: string | number | boolean;
  min?: number;
  max?: number;
  step?: number;
  lines?: number;
  choices?: string[];
  fileTypes?: string[];
}

export type ProjectStatus = 'draft' | 'preview' | 'published' | 'disabled';

export interface ProjectRecord {
  id: string;
  ownerId: string;
  name: string;
  description: string;
  category: string;
  framework: string;
  templateId?: string;
  pythonCode: string;
  inputsConfig: ComponentConfig[];
  outputsConfig: ComponentConfig[];
  status: ProjectStatus;
  isPublished: boolean;
  publicSlug?: string;
  totalVisits: number;
  modelFileName?: string;
  modelFileSize?: number;
  modelFileExt?: string;
  createdAt: Date | null;
  updatedAt: Date | null;
}

export interface ProjectRevision {
  id: string;
  ownerId: string;
  projectId: string;
  summary: string;
  pythonCode: string;
  createdAt: Date | null;
}

export interface PublicDemoRecord {
  slug: string;
  projectId: string;
  ownerId: string;
  ownerName?: string;
  title: string;
  description: string;
  category?: string;
  framework?: string;
  pythonCode: string;
  inputsConfig: ComponentConfig[];
  outputsConfig: ComponentConfig[];
  enabled: boolean;
  visibility: 'public' | 'private';
  shareMode: 'temporary' | 'permanent';
  expiresAt?: string;
  createdAt: Date | null;
  updatedAt: Date | null;
}

export interface DemoVisitEvent {
  id: string;
  slug: string;
  ownerId: string;
  eventType: 'view' | 'prediction';
  referrer: string;
  createdAt: Date | null;
}

export interface UserProfile {
  uid: string;
  email: string;
  displayName: string;
  photoURL?: string;
  bio?: string;
  theme: 'dark' | 'light';
  createdAt: Date | null;
  updatedAt: Date | null;
}

export interface ExecutionOutputItem {
  type: OutputComponentType;
  label: string;
  value: unknown;
  mimeType?: string;
  width?: number;
  height?: number;
  mode?: string;
  sizeBytes?: number;
  durationSec?: number;
  sampleRate?: number;
  channels?: number;
  error?: string;
}

export interface ExecutionInterfaceSpec {
  title?: string;
  description?: string;
  launched?: boolean;
  inputs: ComponentConfig[];
  outputs: ComponentConfig[];
}

export interface ExecutionResult {
  ok: boolean;
  engine?: string;
  outputs?: ExecutionOutputItem[];
  interface?: ExecutionInterfaceSpec | null;
  error?: string;
  errorType?: string;
  line?: number | null;
  traceback?: string;
  stdout?: string;
  stderr?: string;
  durationMs?: number;
  schema?: {
    title?: string;
    description?: string;
    function?: {
      name: string;
      doc: string;
      parameters: Array<{
        name: string;
        annotation: string | null;
        hasDefault: boolean;
        default: unknown;
      }>;
    };
  };
}

export interface UploadedModelInfo {
  modelId: string;
  originalName: string;
  extension: string;
  sizeBytes: number;
  uploadedAt: string;
  validSignature: boolean;
  requiredLibrary: string;
  installed: boolean;
  note: string;
}

export interface TemplateDefinition {
  id: string;
  title: string;
  description: string;
  category: string;
  framework: string;
  instructions: string;
  pythonCode: string;
  inputsConfig: ComponentConfig[];
  outputsConfig: ComponentConfig[];
}

export type NavSection =
  | 'overview'
  | 'projects'
  | 'studio'
  | 'templates'
  | 'docs'
  | 'api'
  | 'settings'
  | 'support';

export interface ServerHealthInfo {
  ok: boolean;
  executionEnabled?: boolean;
  executionReady?: boolean;
  executionEngine?: string;
  remoteReachable?: boolean;
  e2bConfigured?: boolean;
  e2bSdkInstalled?: boolean;
  e2bProbeStatus?: 'unchecked' | 'passed' | 'failed';
  e2bProbeVerified?: boolean;
  e2bProbeCheckedAt?: number | null;
  e2bProbeDurationMs?: number | null;
  e2bProbeError?: string | null;
  e2bReady?: boolean;
  runnerVersion?: string | null;
  interfaceMetadataSupported?: boolean;
  imageSerializationSupported?: boolean;
  audioSerializationSupported?: boolean;
  audioUploadBytesSupported?: boolean;
  imageUploadBytesSupported?: boolean;
  fileUploadBytesSupported?: boolean;
  pdfTextExtractionSupported?: boolean;
  defaultSandboxPackages?: string[];
  e2bProbePypdfAvailable?: boolean | null;
  e2bProbePypdfVersion?: string | null;
  e2bProbePypdfError?: string | null;
  allowedPackages?: string[];
  authConfigured?: boolean;
  pickleEnabled?: boolean;
  error?: string;
  pythonVersion: string | null;
  cloudflaredInstalled: boolean;
  packages: Record<string, boolean>;
  maxUploadMb: number;
  executionTimeoutSec: number;
  memoryLimitMb: number;
}
