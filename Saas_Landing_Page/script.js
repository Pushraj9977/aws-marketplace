const form = document.getElementsByClassName('form-signin')[0];
const showAlert = (cssClass, message) => {
  const html = `
    <div class="alert alert-${cssClass} alert-dismissible" role="alert" style="max-height: 400px; overflow-y: auto; text-align: left;">
        <div>${message}</div>
        <button class="close" type="button" data-dismiss="alert" aria-label="Close" style="position: absolute; right: 15px; top: 10px;">
            <span aria-hidden="true">×</span>
        </button>
    </div>`;
  document.querySelector('#alert').innerHTML = html;
  window.scrollTo({ top: 0, behavior: 'smooth' });
};
const formToJSON = (elements) => [].reduce.call(elements, (data, element) => {
  data[element.name] = element.value;
  return data;
}, {});
const getUrlParameter = (name) => {
  name = name.replace(/[\[]/, '\\[').replace(/[\]]/, '\\]');
  const regex = new RegExp(`[\\?&]${name}=([^&#]*)`);
  const results = regex.exec(location.search);
  return results === null ? '' : decodeURIComponent(results[1].replace(/\+/g, ' '));
};
const REGION_ENDPOINTS = {
  'eu-central-1': 'https://penuu7szkh.execute-api.eu-central-1.amazonaws.com/Prod/marketplace/register/',
  'eu-west-1': 'https://n1ov1cldi8.execute-api.eu-west-1.amazonaws.com/Prod/marketplace/register/',
  'us-west-2': 'https://3kxu6equza.execute-api.us-west-2.amazonaws.com/Prod/marketplace/register/',
  'us-east-1': 'https://prfia7asy5.execute-api.us-east-1.amazonaws.com/Prod/marketplace/register/',
  'ap-southeast-1': 'https://aisbincbaa.execute-api.ap-southeast-1.amazonaws.com/Prod/marketplace/register/',
  'ap-southeast-2': 'https://7r8v7kopje.execute-api.ap-southeast-2.amazonaws.com/Prod/marketplace/register/',
};
const handleFormSubmit = (event) => {
  event.preventDefault();
  const regToken = getUrlParameter('x-amzn-marketplace-token');
  if (!regToken) {
    showAlert('danger',
      'Registration Token Missing. Please go to AWS Marketplace and follow the instructions to set up your account!');
  } else {
    const data = formToJSON(form.elements);
    // API Gateway expects "marketplace_token" instead of "regToken"
    data.marketplace_token = regToken;
    data.target_region = data.awsRegion || 'eu-central-1';

    const lambdaUrl = REGION_ENDPOINTS[data.target_region] || REGION_ENDPOINTS['eu-central-1'];
    
    fetch(lambdaUrl, {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json'
      },
      body: JSON.stringify(data)
    })
    .then(async response => {
      if (response.ok) {
         showAlert('primary', "Registration successful! Environment provisioning has started.");
      } else {
         const errData = await response.json().catch(()=>({}));
         showAlert('danger', "Error during registration: " + (errData.error || response.status));
      }
      console.log('API Gateway registration status:', response.status);
    })
    .catch(error => {
      showAlert('danger', "Network error occurred.");
      console.error('API Gateway registration error:', error);
    });
  }
};
form.addEventListener('submit', handleFormSubmit);
const regToken = getUrlParameter('x-amzn-marketplace-token');
if (!regToken) {
  showAlert('danger', 'Registration Token Missing. Please go to AWS Marketplace and follow the instructions to set up your account!');
}
