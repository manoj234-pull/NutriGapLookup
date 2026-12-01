"""Explicit tracing of public development evaluations, never enabled implicitly."""
from contextlib import contextmanager


class CaseTrace:
    def __init__(self, *, client, project, case_id, run_tree_class=None, metadata=None, example_id=None):
        if run_tree_class is None:
            from langsmith.run_trees import RunTree
            run_tree_class = RunTree
        self.tree_class = run_tree_class
        self.client, self.project, self.case_id = client, project, case_id
        self.metadata = {'case_id':case_id, 'prompt_version':'bounded_roles_v1',
                         'dataset_version':'nhanes_300_v1', 'scope':'offline_partial_assessment',
                         **(metadata or {})}
        self.root = None
        self.finished = False
        self.example_id = example_id

    @contextmanager
    def case(self, inputs):
        self.root = self.tree_class(name='nutrition_gap_assessment', run_type='chain',
            inputs=inputs, client=self.client, project_name=self.project,
            reference_example_id=self.example_id, extra={'metadata':self.metadata})
        self.root.post()
        try:
            yield self
        except Exception as error:
            self.root.end(error=type(error).__name__)
            self.finished = True
            raise
        finally:
            if not self.finished:
                self.root.end()
            self.root.patch()

    @contextmanager
    def child(self, name, run_type, inputs, metadata=None):
        child = self.root.create_child(name=name, run_type=run_type, inputs=inputs,
                                      extra={'metadata':metadata or {}})
        child.post()
        outputs = {}
        try:
            yield outputs
            child.end(outputs=outputs)
        except Exception as error:
            child.end(error=type(error).__name__)
            raise
        finally:
            child.patch()

    def finish(self, output):
        self.root.end(outputs=output)
        self.finished = True


def make_client():
    import os
    from dotenv import load_dotenv
    from langsmith import Client
    load_dotenv()
    return Client(api_key=os.environ['LANGSMITH_API_KEY'],
                  api_url=os.getenv('LANGSMITH_ENDPOINT') or 'https://api.smith.langchain.com',
                  workspace_id=os.getenv('LANGSMITH_WORKSPACE_ID') or None,
                  auto_batch_tracing=False, timeout_ms=15000)
