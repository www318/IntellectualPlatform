import { Button, EmptyState, PageHead } from "../ui";
import { useNavigate } from "../router";

/**
 * 地址无法解析时的页面。
 *
 * 地址栏保持原样，方便用户核对输错在哪里；提供两个明确出口，而不是静默把用户
 * 丢进工作空间（那会让人误以为链接是好的、只是页面没加载出来）。
 */
export function NotFoundPage({ path }: { path: string }) {
  const navigate = useNavigate();

  return (
    <section className="view active" data-panel="not-found">
      <PageHead
        title="页面不存在"
        description={`地址 #/${path} 没有对应的视图。`}
      />
      <EmptyState
        title="没有这个页面"
        description="可能是链接过期、地址输入有误，或该视图已被移除。地址栏保持不变，方便你核对。"
        action={
          <>
            <Button variant="primary" onClick={() => navigate("workspace")}>
              打开代码工作台
            </Button>
            <Button onClick={() => navigate("agent-board")}>打开 Agent 看板</Button>
          </>
        }
      />
    </section>
  );
}
