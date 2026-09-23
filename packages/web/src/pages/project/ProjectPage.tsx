import { useQuery } from '@tanstack/react-query';
import { useParams } from 'react-router';
import { projectsApi } from '../../lib/projects';
import './project.css';

export function ProjectPage() {
  const { projectId = '' } = useParams();
  const project = useQuery({
    queryKey: ['projects', projectId],
    queryFn: () => projectsApi.get(projectId),
  });

  return (
    <div className="project-page">
      {project.isPending ? (
        <p role="status">불러오는 중</p>
      ) : project.isError ? (
        <p role="alert">{project.error.message}</p>
      ) : (
        <header>
          <h1>{project.data.name}</h1>
          {project.data.description && <p>{project.data.description}</p>}
        </header>
      )}
    </div>
  );
}
