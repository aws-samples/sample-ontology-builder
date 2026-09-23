import { useMutation, useQueryClient } from '@tanstack/react-query';
import { useState, type FormEvent } from 'react';
import { Button } from '../../components/Button';
import { Dialog } from '../../components/Dialog';
import { projectsApi } from '../../lib/projects';

export function CreateProjectDialog({ open, onClose }: { open: boolean; onClose: () => void }) {
  const queryClient = useQueryClient();
  const [name, setName] = useState('');
  const [description, setDescription] = useState('');
  const create = useMutation({
    mutationFn: projectsApi.create,
    onSuccess: async () => {
      await queryClient.invalidateQueries({ queryKey: ['projects'] });
      close();
    },
  });

  function close() {
    setName('');
    setDescription('');
    create.reset();
    onClose();
  }

  function submit(event: FormEvent) {
    event.preventDefault();
    create.mutate({ name: name.trim(), description: description.trim() });
  }

  return (
    <Dialog open={open} title="새 프로젝트" onClose={close}>
      <form className="create-project-form" onSubmit={submit}>
        <label className="field">
          이름
          <input
            required
            autoFocus
            maxLength={80}
            value={name}
            onChange={(event) => setName(event.target.value)}
          />
        </label>
        <label className="field">
          설명
          <textarea
            maxLength={500}
            value={description}
            onChange={(event) => setDescription(event.target.value)}
          />
        </label>
        {create.isError && (
          <p className="create-project-error" role="alert">
            {create.error.message}
          </p>
        )}
        <div className="create-project-actions">
          <Button variant="ghost" onClick={close}>
            취소
          </Button>
          <Button type="submit" disabled={!name.trim() || create.isPending}>
            만들기
          </Button>
        </div>
      </form>
    </Dialog>
  );
}
