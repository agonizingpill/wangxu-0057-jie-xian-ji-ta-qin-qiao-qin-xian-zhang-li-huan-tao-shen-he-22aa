"""Learn correlated bench tension and bridge action in a joint latent space."""
from hashlib import sha256
import json

import numpy as np
from sklearn.cross_decomposition import PLSRegression

from core.errors import DomainError
from domain.history import INPUTS, OUTPUTS


def fit_predict(train_rows, query_rows, *, scope_message="Instrument or kit measurements outside observed scope"):
    """Fit a three-component PLS on train_rows and predict every query row.

    Raises DomainError when the fit corpus is too small/rank deficient or when
    any queried point falls outside the observed feature range.
    """
    if len(train_rows)<20:
        raise DomainError(409,"Not enough same-bridge workbench measurements")
    features=np.array([[row[key] for key in INPUTS] for row in train_rows],dtype=float)
    targets=np.array([[row[key] for key in OUTPUTS] for row in train_rows],dtype=float)
    points=np.array([[row[key] for key in INPUTS] for row in query_rows],dtype=float)
    minimum=features.min(axis=0)
    maximum=features.max(axis=0)
    if np.any(points<minimum,axis=1).any() or np.any(points>maximum,axis=1).any():
        raise DomainError(409,scope_message)
    model=PLSRegression(n_components=3)
    if np.linalg.matrix_rank(features-features.mean(axis=0))<3:
        raise DomainError(409,"Workbench corpus is rank deficient")
    model.fit(features,targets)
    return model.predict(points)


def infer(record,references):
    predicted=fit_predict(references,[record])[0]
    return {"tension":round(float(predicted[0]),4),"action":round(float(predicted[1]),4),
            "training_rows":len(references),"latent_components":3},sha256(json.dumps(references,sort_keys=True).encode()).hexdigest()
