import { Settings } from 'lucide-react';
import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Button } from '../../components/Button';
import type { Project } from '../../lib/projects';
import { EditProjectDialog } from '../projects/ProjectDialogs';

/** The existing project editor, opened without leaving the current conversation. */
export function ProjectSettingsControl({ project }: { project: Project }) {
  const { t } = useTranslation('projects');
  const [open, setOpen] = useState(false);
  return (
    <>
      <Button
        variant="secondary"
        className="header-project-settings"
        title={t('settings')}
        aria-label={t('settings')}
        aria-haspopup="dialog"
        aria-expanded={open}
        onClick={() => setOpen(true)}
      >
        <Settings size={17} aria-hidden="true" />
        <span className="project-settings-label">{t('settings')}</span>
      </Button>
      {open && (
        <EditProjectDialog project={project} title={t('settings')} onClose={() => setOpen(false)} />
      )}
    </>
  );
}
