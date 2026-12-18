'use client';

import { useQuery } from '@tanstack/react-query';
import { HeadlessPMClient } from '@/lib/api/client';
import { seenRecently } from '@/legacy/agent-status';
import { PageLayout } from '@/components/layout/page-layout';
import { StatsWidget } from '@/components/ui/stats-widget';
import { EpicProgressCard } from '@/components/epics/epic-progress-card';
import { useEpics, useTasks, useAgents } from '@/lib/hooks/useApi';
import { Card, CardContent, CardDescription, CardHeader } from '@/components/ui/card';
import { Badge } from '@/components/ui/badge';
import { ScrollArea } from '@/components/ui/scroll-area';
import { Skeleton } from '@/components/ui/skeleton';
import { 
  Briefcase, 
  Users, 
  CheckCircle2, 
  Activity,
  Server
} from 'lucide-react';
import { TaskStatus } from '@/lib/types';

const apiClient = new HeadlessPMClient();
const workStatuses = [TaskStatus.UnderWork, TaskStatus.DevDone, TaskStatus.QADone, TaskStatus.DocumentationDone];

export function LegacyOverview() {
  const { data: epics, isLoading: epicsLoading } = useEpics();
  const { data: tasks, isLoading: tasksLoading } = useTasks();
  const { data: agents, isLoading: agentsLoading } = useAgents();
  const { data: services, isLoading: servicesLoading } = useQuery({
    queryKey: ['service-observations'], queryFn: () => apiClient.getServiceObservations(), retry: false,
  });
  const complete = tasks?.filter(({ status }) => status === TaskStatus.Committed).length;
  const inProgress = tasks?.filter(({ status }) => workStatuses.includes(status)).length;
  const now = Date.now();
  const recentlySeen = agents?.filter(({ last_seen }) => seenRecently(last_seen, now)).length;
  const recentTasks = [...(tasks ?? [])].sort((a, b) =>
    Date.parse(b.updated_at ?? b.created_at) - Date.parse(a.updated_at ?? a.created_at)).slice(0, 5);

  return (
    <PageLayout>
      <div className="space-y-6">
        {/* Header */}
        <div>
          <h1 className="text-3xl font-bold">Project Overview</h1>
          <p className="text-muted-foreground mt-1">
            Real-time dashboard for Headless PM
          </p>
        </div>

        {/* Stats Grid */}
        <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-4 gap-4">
          <StatsWidget
            title="Total Tasks"
            value={tasks?.length ?? (tasksLoading ? 'Loading…' : 'Unavailable')}
            href="/tasks"
            description={inProgress === undefined ? undefined : `${inProgress} in progress`}
            icon={<Briefcase className="h-4 w-4" />}
          />
          <StatsWidget
            title="Completed"
            value={complete ?? (tasksLoading ? 'Loading…' : 'Unavailable')}
            href="/tasks?status=committed"
            description="Tasks with committed status"
            icon={<CheckCircle2 className="h-4 w-4 text-green-600" />}
          />
          <StatsWidget
            title="Registered Agents"
            value={agents?.length ?? (agentsLoading ? 'Loading…' : 'Unavailable')}
            href="/agents"
            description={recentlySeen === undefined ? undefined : `${recentlySeen} seen in the last five minutes`}
            icon={<Users className="h-4 w-4" />}
          />
          <StatsWidget
            title="Services"
            value={services?.length ?? (servicesLoading ? 'Loading…' : 'Unavailable')}
            href="/health#legacy-services"
            description="Service registry observations"
            icon={<Server className="h-4 w-4" />}
          />
        </div>

        {/* Main Content Grid */}
        <div className="grid grid-cols-1 lg:grid-cols-3 gap-6">
          {/* Epics Section - 2 columns wide */}
          <div className="lg:col-span-2 space-y-4">
            <div className="flex items-center justify-between">
              <h2 className="text-xl font-semibold">Active Epics</h2>
              <Badge variant="secondary">{epics?.length || 0} total</Badge>
            </div>
            
            {epicsLoading ? (
              <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
                {[1, 2, 3, 4].map(i => (
                  <Skeleton key={i} className="h-48" />
                ))}
              </div>
            ) : (
              <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
                {epics?.map(epic => (
                  <EpicProgressCard key={epic.id} epic={epic} />
                ))}
                {(!epics || epics.length === 0) && (
                  <Card className="col-span-2">
                    <CardContent className="flex flex-col items-center justify-center py-8">
                      <Briefcase className="h-12 w-12 text-muted-foreground mb-2" />
                      <p className="text-muted-foreground">No epics created yet</p>
                    </CardContent>
                  </Card>
                )}
              </div>
            )}
          </div>

          {/* Activity Feed - 1 column wide */}
          <div className="space-y-4">
            <div className="flex items-center justify-between">
              <h2 className="text-xl font-semibold">Recent Activity</h2>
              <Activity className="h-4 w-4 text-muted-foreground" />
            </div>
            
            <Card>
              <CardHeader className="pb-3">
                <CardDescription>Latest task updates</CardDescription>
              </CardHeader>
              <CardContent>
                <ScrollArea className="h-[400px]">
                  <div className="space-y-4">
                    {recentTasks.map((task) => (
                      <div key={task.id} className="flex items-start gap-3 pb-3 border-b last:border-0">
                        <div className="flex-1 space-y-1">
                          <p className="text-sm font-medium leading-none">
                            {task.title}
                          </p>
                          <div className="flex items-center gap-2 text-xs text-muted-foreground">
                            <Badge variant="outline" className="text-xs">
                              {task.status.replace('_', ' ')}
                            </Badge>
                            {task.locked_by && (
                              <span>• {task.locked_by}</span>
                            )}
                          </div>
                        </div>
                      </div>
                    ))}
                    {recentTasks.length === 0 && (
                      <p className="text-sm text-muted-foreground text-center py-4">
                        No recent activity
                      </p>
                    )}
                  </div>
                </ScrollArea>
              </CardContent>
            </Card>

          </div>
        </div>
      </div>
    </PageLayout>
  );
}
