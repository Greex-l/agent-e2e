# Hybrid retrieval ablation

Corpus: 6 pages, 9 local chunks; lagging pages: KB-105.

| Variant | Top-1 | Hit@3 | Found | MRR | Fresh page found |
| --- | --- | --- | --- | --- | --- |
| vector | 0.75 | 0.875 | 0.875 | 0.812 | 0 |
| hybrid | 0.875 | 0.875 | 1.0 | 0.896 | 1 |
| hybrid+rerank | 0.75 | 0.875 | 1.0 | 0.833 | 1 |

| Query | Expected | Variant | Rank | Top page | CQL |
| --- | --- | --- | --- | --- | --- |
| apply PAPER10 offer code discount total | KB-101 | vector | 1 | KB-101 | False |
| apply PAPER10 offer code discount total | KB-101 | hybrid | 1 | KB-101 | True |
| apply PAPER10 offer code discount total | KB-101 | hybrid+rerank | 1 | KB-101 | True |
| cleanup owned basket verify 404 | KB-102 | vector | 1 | KB-102 | False |
| cleanup owned basket verify 404 | KB-102 | hybrid | 1 | KB-102 | True |
| cleanup owned basket verify 404 | KB-102 | hybrid+rerank | 1 | KB-102 | True |
| create draft order studio workspace | KB-103 | vector | 1 | KB-103 | False |
| create draft order studio workspace | KB-103 | hybrid | 1 | KB-103 | True |
| create draft order studio workspace | KB-103 | hybrid+rerank | 1 | KB-103 | True |
| pagination next page duplicate rows | KB-104 | vector | 1 | KB-104 | False |
| pagination next page duplicate rows | KB-104 | hybrid | 1 | KB-104 | True |
| pagination next page duplicate rows | KB-104 | hybrid+rerank | 1 | KB-104 | True |
| returns policy within 30 days receipt | KB-105 | vector | None | KB-104 | False |
| returns policy within 30 days receipt | KB-105 | hybrid | 6 | KB-104 | True |
| returns policy within 30 days receipt | KB-105 | hybrid+rerank | 6 | KB-102 | True |
| loading overlay intercepts pointer events | KB-104 | vector | 1 | KB-104 | False |
| loading overlay intercepts pointer events | KB-104 | hybrid | 1 | KB-104 | True |
| loading overlay intercepts pointer events | KB-104 | hybrid+rerank | 1 | KB-104 | True |
| search request dropped unavailable | KB-103 | vector | 1 | KB-103 | False |
| search request dropped unavailable | KB-103 | hybrid | 1 | KB-103 | True |
| search request dropped unavailable | KB-103 | hybrid+rerank | 1 | KB-103 | True |
| studio workspace tenant layout | KB-103 | vector | 2 | KB-106 | False |
| studio workspace tenant layout | KB-103 | hybrid | 1 | KB-103 | True |
| studio workspace tenant layout | KB-103 | hybrid+rerank | 2 | KB-106 | True |
