import type { ReactNode } from 'react';
import { AuthorShell } from '@/components/AuthorShell';
import './workbench.css';

export default function AuthorLayout({ children }: { children: ReactNode }) {
  return <AuthorShell>{children}</AuthorShell>;
}
