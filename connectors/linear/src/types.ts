export type LinearSyncState = {
  /** Missing until a sync has finished. */
  last_sync_at?: string;
};

export type LinearSourceConfig = {
  team_keys?: string[];
};

export type LinearCredentials = {
  api_key: string;
};

type TeamRef = { id: string };
type UserRef = { email: string };

/** Where a document lives in Linear, which decides who can open it. */
export type DocumentAccess = {
  /** Outside any team, project or other parent. */
  isWorkspaceLevel: boolean;
  /** Set on personal documents. Only this user and `sharedWith` can open those. */
  personalUser: UserRef | null;
  sharedWith: { user: UserRef }[];
  team: TeamRef | null;
  project: { teams: { nodes: TeamRef[] } } | null;
  issue: { team: TeamRef; sharedAccess: { sharedWithUsers: UserRef[] } } | null;
  cycle: { team: TeamRef } | null;
  /** Without a lead team, the whole workspace can see the initiative. */
  initiative: { leadTeam: TeamRef | null } | null;
  release: { pipeline: { teams: { nodes: TeamRef[] } } } | null;
};

export type LinearExtra = {
  linear: {
    team_id?: string | null;
    project_id?: string | null;
  };
};

export type LinearAttributes = {
  status?: string | null;
  priority?: string | null;
  labels?: string | null;
  assignee?: string | null;
  assignee_email?: string | null;
  team?: string | null;
  identifier?: string;
  project_name?: string | null;
  health?: string | null;
  lead?: string | null;
};
