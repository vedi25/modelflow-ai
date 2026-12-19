import {
  collection,
  doc,
  getDoc,
  getDocs,
  setDoc,
  updateDoc,
  deleteDoc,
  addDoc,
  query,
  where,
  limit,
  serverTimestamp,
  type Timestamp,
} from 'firebase/firestore';
import { db, handleFirestoreError, OperationType } from '../lib/firebase';
import type {
  ComponentConfig,
  DemoVisitEvent,
  ProjectRecord,
  ProjectRevision,
  ProjectStatus,
  PublicDemoRecord,
  UserProfile,
} from '../types/modelflow';

function toDate(val: unknown): Date | null {
  if (!val) return null;
  if (val instanceof Date) return val;
  if (typeof (val as Timestamp).toDate === 'function') {
    return (val as Timestamp).toDate();
  }
  return null;
}

function sanitizeComponents(list: ComponentConfig[], maxItems: number): ComponentConfig[] {
  return list.slice(0, maxItems).map((c, idx) => {
    const clean: ComponentConfig = {
      id: String(c.id || `comp_${idx}`).slice(0, 64),
      type: c.type,
      label: String(c.label || 'Field').slice(0, 100),
    };
    if (c.placeholder !== undefined) clean.placeholder = String(c.placeholder).slice(0, 200);
    if (c.info !== undefined) clean.info = String(c.info).slice(0, 200);
    if (c.defaultValue !== undefined) clean.defaultValue = c.defaultValue;
    if (c.min !== undefined && Number.isFinite(Number(c.min))) clean.min = Number(c.min);
    if (c.max !== undefined && Number.isFinite(Number(c.max))) clean.max = Number(c.max);
    if (c.step !== undefined && Number.isFinite(Number(c.step))) clean.step = Number(c.step);
    if (c.lines !== undefined && Number.isFinite(Number(c.lines))) clean.lines = Math.max(1, Math.min(20, Number(c.lines)));
    if (Array.isArray(c.choices)) clean.choices = c.choices.slice(0, 30).map((s) => String(s).slice(0, 80));
    if (Array.isArray(c.fileTypes)) clean.fileTypes = c.fileTypes.slice(0, 15).map((s) => String(s).slice(0, 20));
    return clean;
  });
}

function mapProject(id: string, data: Record<string, unknown>): ProjectRecord {
  return {
    id,
    ownerId: String(data.ownerId || ''),
    name: String(data.name || 'Untitled Demo'),
    description: String(data.description || ''),
    category: String(data.category || 'General'),
    framework: String(data.framework || 'Python SDK'),
    templateId: typeof data.templateId === 'string' ? data.templateId : undefined,
    pythonCode: String(data.pythonCode || ''),
    inputsConfig: Array.isArray(data.inputsConfig) ? (data.inputsConfig as ComponentConfig[]) : [],
    outputsConfig: Array.isArray(data.outputsConfig) ? (data.outputsConfig as ComponentConfig[]) : [],
    status: (data.status as ProjectStatus) || 'draft',
    isPublished: Boolean(data.isPublished),
    publicSlug: typeof data.publicSlug === 'string' ? data.publicSlug : undefined,
    totalVisits: typeof data.totalVisits === 'number' ? data.totalVisits : 0,
    modelFileName: typeof data.modelFileName === 'string' ? data.modelFileName : undefined,
    modelFileSize: typeof data.modelFileSize === 'number' ? data.modelFileSize : undefined,
    modelFileExt: typeof data.modelFileExt === 'string' ? data.modelFileExt : undefined,
    createdAt: toDate(data.createdAt),
    updatedAt: toDate(data.updatedAt),
  };
}

// ---------------------------------------------------------------------------
// User Profile (PII-isolated)
// ---------------------------------------------------------------------------
export async function getUserProfile(uid: string): Promise<UserProfile | null> {
  const path = `users/${uid}/profile/info`;
  try {
    const snap = await getDoc(doc(db, 'users', uid, 'profile', 'info'));
    if (!snap.exists()) return null;
    const d = snap.data();
    return {
      uid: String(d.uid),
      email: String(d.email),
      displayName: String(d.displayName),
      photoURL: typeof d.photoURL === 'string' ? d.photoURL : '',
      bio: typeof d.bio === 'string' ? d.bio : '',
      theme: d.theme === 'light' ? 'light' : 'dark',
      createdAt: toDate(d.createdAt),
      updatedAt: toDate(d.updatedAt),
    };
  } catch (error) {
    handleFirestoreError(error, OperationType.GET, path);
  }
}

export async function upsertUserProfile(
  input: {
    uid: string;
    email: string;
    displayName: string;
    photoURL?: string;
    bio?: string;
    theme: 'dark' | 'light';
  },
  isUpdate = false
): Promise<UserProfile> {
  const path = `users/${input.uid}/profile/info`;
  const ref = doc(db, 'users', input.uid, 'profile', 'info');
  try {
    if (isUpdate) {
      await updateDoc(ref, {
        email: input.email.slice(0, 254),
        displayName: input.displayName.slice(0, 80),
        photoURL: (input.photoURL || '').slice(0, 500),
        bio: (input.bio || '').slice(0, 400),
        theme: input.theme,
        updatedAt: serverTimestamp(),
      });
    } else {
      await setDoc(ref, {
        uid: input.uid,
        email: input.email.slice(0, 254),
        displayName: input.displayName.slice(0, 80),
        photoURL: (input.photoURL || '').slice(0, 500),
        bio: (input.bio || '').slice(0, 400),
        theme: input.theme,
        createdAt: serverTimestamp(),
        updatedAt: serverTimestamp(),
      });
    }
    return {
      uid: input.uid,
      email: input.email,
      displayName: input.displayName,
      photoURL: input.photoURL || '',
      bio: input.bio || '',
      theme: input.theme,
      createdAt: new Date(),
      updatedAt: new Date(),
    };
  } catch (error) {
    handleFirestoreError(error, isUpdate ? OperationType.UPDATE : OperationType.CREATE, path);
  }
}

// ---------------------------------------------------------------------------
// Projects CRUD
// ---------------------------------------------------------------------------
export async function listUserProjects(uid: string): Promise<ProjectRecord[]> {
  const path = 'projects';
  try {
    const q = query(
      collection(db, path),
      where('ownerId', '==', uid),
      limit(100)
    );
    const snap = await getDocs(q);
    const items = snap.docs.map((d) => mapProject(d.id, d.data() as Record<string, unknown>));
    return items.sort((a, b) => (b.updatedAt?.getTime() || 0) - (a.updatedAt?.getTime() || 0));
  } catch (error) {
    handleFirestoreError(error, OperationType.LIST, path);
  }
}

export async function createProject(
  uid: string,
  input: {
    name: string;
    description: string;
    category: string;
    framework: string;
    templateId?: string;
    pythonCode: string;
    inputsConfig: ComponentConfig[];
    outputsConfig: ComponentConfig[];
  }
): Promise<ProjectRecord> {
  const path = 'projects';
  try {
    const payload: Record<string, unknown> = {
      ownerId: uid,
      name: input.name.trim().slice(0, 100) || 'Untitled Demo',
      description: input.description.trim().slice(0, 500),
      category: input.category.trim().slice(0, 60) || 'General',
      framework: input.framework.trim().slice(0, 60) || 'Python SDK',
      pythonCode: input.pythonCode.slice(0, 60000),
      inputsConfig: sanitizeComponents(input.inputsConfig, 20),
      outputsConfig: sanitizeComponents(input.outputsConfig, 12),
      status: 'draft',
      isPublished: false,
      totalVisits: 0,
      createdAt: serverTimestamp(),
      updatedAt: serverTimestamp(),
    };
    if (input.templateId) payload.templateId = input.templateId.slice(0, 80);

    const ref = await addDoc(collection(db, path), payload);
    // Record initial revision snapshot
    await createRevision(uid, ref.id, 'Initial project created', input.pythonCode);
    return {
      id: ref.id,
      ownerId: uid,
      name: payload.name as string,
      description: payload.description as string,
      category: payload.category as string,
      framework: payload.framework as string,
      templateId: input.templateId,
      pythonCode: payload.pythonCode as string,
      inputsConfig: payload.inputsConfig as ComponentConfig[],
      outputsConfig: payload.outputsConfig as ComponentConfig[],
      status: 'draft',
      isPublished: false,
      totalVisits: 0,
      createdAt: new Date(),
      updatedAt: new Date(),
    };
  } catch (error) {
    handleFirestoreError(error, OperationType.CREATE, path);
  }
}

export async function updateProjectContent(
  projectId: string,
  updates: {
    name: string;
    description: string;
    category: string;
    framework: string;
    pythonCode: string;
    inputsConfig: ComponentConfig[];
    outputsConfig: ComponentConfig[];
    status: ProjectStatus;
  }
): Promise<void> {
  const path = `projects/${projectId}`;
  try {
    await updateDoc(doc(db, 'projects', projectId), {
      name: updates.name.trim().slice(0, 100) || 'Untitled Demo',
      description: updates.description.trim().slice(0, 500),
      category: updates.category.trim().slice(0, 60) || 'General',
      framework: updates.framework.trim().slice(0, 60) || 'Python SDK',
      pythonCode: updates.pythonCode.slice(0, 60000),
      inputsConfig: sanitizeComponents(updates.inputsConfig, 20),
      outputsConfig: sanitizeComponents(updates.outputsConfig, 12),
      status: updates.status,
      updatedAt: serverTimestamp(),
    });
  } catch (error) {
    handleFirestoreError(error, OperationType.UPDATE, path);
  }
}

export async function updateProjectModelMeta(
  projectId: string,
  model: { originalName: string; sizeBytes: number; extension: string } | null
): Promise<void> {
  const path = `projects/${projectId}`;
  try {
    await updateDoc(doc(db, 'projects', projectId), {
      modelFileName: model ? model.originalName.slice(0, 180) : '',
      modelFileSize: model ? Math.max(0, model.sizeBytes) : 0,
      modelFileExt: model ? model.extension.slice(0, 20) : '',
      updatedAt: serverTimestamp(),
    });
  } catch (error) {
    handleFirestoreError(error, OperationType.UPDATE, path);
  }
}

export async function updateProjectPublishState(
  projectId: string,
  isPublished: boolean,
  publicSlug: string,
  status: ProjectStatus
): Promise<void> {
  const path = `projects/${projectId}`;
  try {
    await updateDoc(doc(db, 'projects', projectId), {
      isPublished,
      publicSlug: publicSlug.slice(0, 64),
      status,
      updatedAt: serverTimestamp(),
    });
  } catch (error) {
    handleFirestoreError(error, OperationType.UPDATE, path);
  }
}

export async function deleteProject(projectId: string, publicSlug?: string): Promise<void> {
  const path = `projects/${projectId}`;
  try {
    if (publicSlug) {
      try {
        await deleteDoc(doc(db, 'publicDemos', publicSlug));
      } catch {
        // ignore missing publicDemo doc
      }
    }
    await deleteDoc(doc(db, 'projects', projectId));
  } catch (error) {
    handleFirestoreError(error, OperationType.DELETE, path);
  }
}

// ---------------------------------------------------------------------------
// Revisions Subcollection
// ---------------------------------------------------------------------------
export async function createRevision(
  uid: string,
  projectId: string,
  summary: string,
  pythonCode: string
): Promise<void> {
  const path = `projects/${projectId}/revisions`;
  try {
    await addDoc(collection(db, 'projects', projectId, 'revisions'), {
      ownerId: uid,
      projectId,
      summary: summary.trim().slice(0, 140) || 'Saved snapshot',
      pythonCode: pythonCode.slice(0, 60000),
      createdAt: serverTimestamp(),
    });
  } catch (error) {
    handleFirestoreError(error, OperationType.CREATE, path);
  }
}

export async function listRevisions(projectId: string): Promise<ProjectRevision[]> {
  const path = `projects/${projectId}/revisions`;
  try {
    const snap = await getDocs(
      query(collection(db, 'projects', projectId, 'revisions'), limit(30))
    );
    return snap.docs
      .map((d) => {
        const data = d.data();
        return {
          id: d.id,
          ownerId: String(data.ownerId || ''),
          projectId: String(data.projectId || projectId),
          summary: String(data.summary || ''),
          pythonCode: String(data.pythonCode || ''),
          createdAt: toDate(data.createdAt),
        };
      })
      .sort((a, b) => (b.createdAt?.getTime() || 0) - (a.createdAt?.getTime() || 0));
  } catch (error) {
    handleFirestoreError(error, OperationType.LIST, path);
  }
}

// ---------------------------------------------------------------------------
// Public Demos & Visitor Analytics
// ---------------------------------------------------------------------------
export function generateSlug(name: string): string {
  const clean = name
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, '-')
    .replace(/^-+|-+$/g, '')
    .slice(0, 28);
  const rand = Math.random().toString(36).slice(2, 8);
  return `${clean || 'demo'}-${rand}`;
}

export async function publishDemoSnapshot(
  uid: string,
  ownerName: string,
  project: ProjectRecord,
  options: {
    slug: string;
    enabled: boolean;
    visibility: 'public' | 'private';
    shareMode: 'temporary' | 'permanent';
    expiresAt: string;
  }
): Promise<PublicDemoRecord> {
  const path = `publicDemos/${options.slug}`;
  const ref = doc(db, 'publicDemos', options.slug);
  try {
    const existing = await getDoc(ref);
    const payload = {
      ownerName: ownerName.slice(0, 80),
      title: project.name.slice(0, 100),
      description: project.description.slice(0, 500),
      category: project.category.slice(0, 60),
      framework: project.framework.slice(0, 60),
      pythonCode: project.pythonCode.slice(0, 60000),
      inputsConfig: sanitizeComponents(project.inputsConfig, 20),
      outputsConfig: sanitizeComponents(project.outputsConfig, 12),
      enabled: options.enabled,
      visibility: options.visibility,
      shareMode: options.shareMode,
      expiresAt: options.expiresAt.slice(0, 40),
      updatedAt: serverTimestamp(),
    };

    if (existing.exists()) {
      await updateDoc(ref, payload);
    } else {
      await setDoc(ref, {
        ...payload,
        slug: options.slug,
        projectId: project.id,
        ownerId: uid,
        createdAt: serverTimestamp(),
      });
    }

    await updateProjectPublishState(
      project.id,
      options.enabled && options.visibility === 'public',
      options.slug,
      options.enabled ? 'published' : 'disabled'
    );

    return {
      slug: options.slug,
      projectId: project.id,
      ownerId: uid,
      ownerName,
      title: project.name,
      description: project.description,
      category: project.category,
      framework: project.framework,
      pythonCode: project.pythonCode,
      inputsConfig: payload.inputsConfig,
      outputsConfig: payload.outputsConfig,
      enabled: options.enabled,
      visibility: options.visibility,
      shareMode: options.shareMode,
      expiresAt: options.expiresAt,
      createdAt: new Date(),
      updatedAt: new Date(),
    };
  } catch (error) {
    handleFirestoreError(error, OperationType.WRITE, path);
  }
}

export async function getPublicDemo(slug: string): Promise<PublicDemoRecord | null> {
  const path = `publicDemos/${slug}`;
  try {
    const snap = await getDoc(doc(db, 'publicDemos', slug));
    if (!snap.exists()) return null;
    const d = snap.data();
    return {
      slug: String(d.slug),
      projectId: String(d.projectId),
      ownerId: String(d.ownerId),
      ownerName: typeof d.ownerName === 'string' ? d.ownerName : 'Developer',
      title: String(d.title || 'ModelFlow Demo'),
      description: String(d.description || ''),
      category: typeof d.category === 'string' ? d.category : undefined,
      framework: typeof d.framework === 'string' ? d.framework : undefined,
      pythonCode: String(d.pythonCode || ''),
      inputsConfig: Array.isArray(d.inputsConfig) ? (d.inputsConfig as ComponentConfig[]) : [],
      outputsConfig: Array.isArray(d.outputsConfig) ? (d.outputsConfig as ComponentConfig[]) : [],
      enabled: Boolean(d.enabled),
      visibility: d.visibility === 'private' ? 'private' : 'public',
      shareMode: d.shareMode === 'permanent' ? 'permanent' : 'temporary',
      expiresAt: typeof d.expiresAt === 'string' ? d.expiresAt : '',
      createdAt: toDate(d.createdAt),
      updatedAt: toDate(d.updatedAt),
    };
  } catch (error) {
    handleFirestoreError(error, OperationType.GET, path);
  }
}

export async function listUserPublicDemos(uid: string): Promise<PublicDemoRecord[]> {
  const path = 'publicDemos';
  try {
    const snap = await getDocs(
      query(collection(db, path), where('ownerId', '==', uid), limit(100))
    );
    return snap.docs.map((d) => {
      const data = d.data();
      return {
        slug: String(data.slug),
        projectId: String(data.projectId),
        ownerId: String(data.ownerId),
        ownerName: typeof data.ownerName === 'string' ? data.ownerName : 'Developer',
        title: String(data.title || 'ModelFlow Demo'),
        description: String(data.description || ''),
        category: typeof data.category === 'string' ? data.category : undefined,
        framework: typeof data.framework === 'string' ? data.framework : undefined,
        pythonCode: String(data.pythonCode || ''),
        inputsConfig: Array.isArray(data.inputsConfig) ? (data.inputsConfig as ComponentConfig[]) : [],
        outputsConfig: Array.isArray(data.outputsConfig) ? (data.outputsConfig as ComponentConfig[]) : [],
        enabled: Boolean(data.enabled),
        visibility: data.visibility === 'private' ? 'private' : 'public',
        shareMode: data.shareMode === 'permanent' ? 'permanent' : 'temporary',
        expiresAt: typeof data.expiresAt === 'string' ? data.expiresAt : '',
        createdAt: toDate(data.createdAt),
        updatedAt: toDate(data.updatedAt),
      };
    });
  } catch (error) {
    handleFirestoreError(error, OperationType.LIST, path);
  }
}

export async function logDemoVisit(
  slug: string,
  ownerId: string,
  eventType: 'view' | 'prediction'
): Promise<void> {
  const path = `publicDemos/${slug}/visits`;
  try {
    const ref = typeof document !== 'undefined' && document.referrer
      ? new URL(document.referrer).hostname.slice(0, 120)
      : 'direct';
    await addDoc(collection(db, 'publicDemos', slug, 'visits'), {
      slug,
      ownerId,
      eventType,
      referrer: ref || 'direct',
      createdAt: serverTimestamp(),
    });
  } catch {
    // Non-fatal analytics write
  }
}

export async function listDemoVisits(slug: string): Promise<DemoVisitEvent[]> {
  const path = `publicDemos/${slug}/visits`;
  try {
    const snap = await getDocs(query(collection(db, 'publicDemos', slug, 'visits'), limit(200)));
    return snap.docs
      .map((d) => {
        const data = d.data();
        return {
          id: d.id,
          slug: String(data.slug || slug),
          ownerId: String(data.ownerId || ''),
          eventType: data.eventType === 'prediction' ? ('prediction' as const) : ('view' as const),
          referrer: String(data.referrer || 'direct'),
          createdAt: toDate(data.createdAt),
        };
      })
      .sort((a, b) => (b.createdAt?.getTime() || 0) - (a.createdAt?.getTime() || 0));
  } catch (error) {
    handleFirestoreError(error, OperationType.LIST, path);
  }
}
