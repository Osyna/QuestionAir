import { Quiz } from '@/components/Quiz';

export default async function FormPage({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  return <main className="min-h-screen p-8">
    <div className="max-w-2xl mx-auto">
      <h1 className="text-3xl font-bold text-center mb-8">QuestionAir</h1>
      <Quiz key={id} formId={id} />
    </div>
  </main>;
}
