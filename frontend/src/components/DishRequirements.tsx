export function DishRequirements({ labels }: { labels?: string[] }) {
  if (!labels?.length) return null;
  return (
    <span className="dish-requirements" role="group" aria-label="这道菜符合的需求">
      {labels.map(label => <span className="requirement-chip" key={label}>{label}</span>)}
    </span>
  );
}
