# ModelFlow AI Security Rules Specification

## Data Invariants
1. User profiles under `/users/{userId}/profile/{docId}` contain PII (`email`) and are strictly readable and writable only by `request.auth.uid == userId`.
2. Projects under `/projects/{projectId}` belong strictly to `ownerId`; non-owners cannot `get`, `list`, `create`, `update`, or `delete`.
3. Project revisions under `/projects/{projectId}/revisions/{revisionId}` verify parent project existence and ownership via `get()`.
4. Public demos under `/publicDemos/{slug}` allow anonymous `get` ONLY when `enabled == true && visibility == 'public'`; `list` is strictly restricted to the owning developer.
5. Public demo analytics events under `/publicDemos/{slug}/visits/{visitId}` are append-only, bounded in schema/size, and verify the referenced parent demo is enabled and public; only the demo owner can `get` or `list` analytics.
6. Every timestamp (`createdAt`, `updatedAt`) is strictly validated against `request.time`.
7. Every ID path variable is validated with `isValidId()` matching `^[a-zA-Z0-9_-]+$` and `size() <= 128`.

## Adversarial Test Cases ("Dirty Dozen")
1. Unauthenticated read on `/projects/{id}` -> `PERMISSION_DENIED`.
2. Non-owner `get` or `list` on `/users/{otherUid}/profile/info` -> `PERMISSION_DENIED`.
3. Create project with spoofed `ownerId != request.auth.uid` -> `PERMISSION_DENIED`.
4. Shadow update adding `isAdmin: true` to `/projects/{id}` -> `PERMISSION_DENIED`.
5. Update immutable `ownerId` or `createdAt` on `/projects/{id}` -> `PERMISSION_DENIED`.
6. Create project with >60,000 char `pythonCode` or oversized `inputsConfig` array -> `PERMISSION_DENIED`.
7. Create project with client-supplied fake timestamp `createdAt` -> `PERMISSION_DENIED`.
8. Unauthenticated `list` on `/publicDemos` -> `PERMISSION_DENIED`.
9. Unauthenticated `get` on disabled or private `/publicDemos/{slug}` -> `PERMISSION_DENIED`.
10. Create revision referencing nonexistent or foreign `projectId` -> `PERMISSION_DENIED`.
11. Inject oversized junk document ID (>128 chars or special characters) -> `PERMISSION_DENIED`.
12. Create visit event on disabled demo or with mismatched `ownerId` -> `PERMISSION_DENIED`.
